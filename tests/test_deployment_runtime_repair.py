"""Deployment capacity, upgrade, frontend health and cache-preserving retry."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / 'distribution/deployment'


def exporter():
    spec = importlib.util.spec_from_file_location('repair_kit_export', BUNDLE / 'export.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DeploymentRuntimeRepairTests(unittest.TestCase):
    def test_windows_route_probe_checks_primary_and_worker_identity(self):
        import base64
        from pi_platform.adapters.retrieval.llama_cpp_embedding_model import LlamaCppEmbeddingModel
        from pi_platform.adapters.retrieval.gguf_artifacts import GEMMA_MODEL_ALIAS
        from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError

        script = (BUNDLE / 'compose.ps1').read_text()
        probe = script.split("$probe = @'\n", 1)[1].split("\n'@", 1)[0]
        expected = dict(backend="cuda", transport="container", endpoint="http://embeddings:8769",
                        cpu="http://embedding-cpu:8769", cuda="primary", vulkan="", worker="")
        env = dict(PI_TARGET_ROOT="/", PI_INFERENCE_BACKEND="cuda", PI_LLAMA_ENDPOINT=expected["endpoint"],
                   PI_EMBED_POOL_CPU=expected["cpu"], PI_EMBED_POOL_CUDA="primary")
        config = base64.b64encode(json.dumps(expected).encode()).decode()
        with patch.object(os, 'geteuid', return_value=1000, create=True), \
                patch.dict(os.environ, env, clear=True), patch.object(sys, 'argv', ['probe', config]), \
                patch.object(LlamaCppEmbeddingModel, '_request', autospec=True) as request:
            valid = {"data": [{"id": GEMMA_MODEL_ALIAS}]}
            request.return_value = valid
            exec(probe, {})
            self.assertEqual([(call.args[0].endpoint, call.args[1]) for call in request.call_args_list],
                             [(expected["endpoint"], "/v1/models"), (expected["cpu"], "/v1/models")])
            request.side_effect = [valid, {"data": [{"id": "wrong"}]}]
            with self.assertRaises(EmbeddingEndpointError):
                exec(probe, {})

    def test_fresh_kit_binds_release_image_and_upgrade_preserves_override(self):
        with tempfile.TemporaryDirectory() as raw:
            source, dest = Path(raw) / 'source', Path(raw) / 'kit'
            shutil.copytree(BUNDLE, source)
            image = 'ghcr.io/shkirmantsev/project-intelligence@sha256:' + 'a' * 64
            (source / 'asset-release.json').write_text(json.dumps({
                'schema_version': 1, 'release_status': 'verified', 'application_image': image}))
            (source / 'assets-lock.json').write_text('{}')
            module = exporter()
            module.export(source, dest)
            self.assertIn('PI_IMAGE=' + image, (dest / 'deployment.env').read_text())
            # Exact operator bytes: text mode would translate CRLF to CRCRLF
            # on Windows before the exporter ever sees the fixture.
            original = b'PI_IMAGE=operator:override\r\n'
            (dest / 'deployment.env').write_bytes(original)
            self.assertEqual((dest / 'deployment.env').read_bytes(), original)
            module.export(source, dest, upgrade=True)
            self.assertEqual((dest / 'deployment.env').read_bytes(), original)

    def test_operator_frontend_name_survives_template_upgrade(self):
        # Export/upgrade is a portable filesystem contract, independent of the
        # host Docker installation or Windows Docker CLI plugin startup.
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / 'kit'
            self._export_branded_kit(dest)
            self.assertIn('PI_WEBUI_NAME=ProjectExpert - regression',
                          (dest / 'deployment.env').read_text())
            ui = yaml.safe_load((dest / 'compose.yaml').read_text())['services']['open-webui']
            self.assertRegex(ui['environment']['WEBUI_NAME'], r'^\$\{PI_WEBUI_NAME(?::-.*?)?\}$')

    @staticmethod
    def _export_branded_kit(dest):
        module = exporter()
        module.export(BUNDLE, dest)
        with (dest / 'deployment.env').open('a') as stream:
            stream.write('\nPI_WEBUI_NAME=ProjectExpert - regression\n')
        module.export(BUNDLE, dest, upgrade=True)

    @unittest.skipUnless(os.name != 'nt' and shutil.which('docker'),
                         'Linux Compose integration; portable upgrade is tested separately')
    def test_compose_uses_operator_frontend_name_after_upgrade(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / 'kit'
            self._export_branded_kit(dest)
            result = subprocess.run(['docker', 'compose', '--env-file', str(dest / 'deployment.env'),
                '-f', str(dest / 'compose.yaml'), '--profile', 'open-webui', 'config', '--format', 'json'],
                env={**{k: v for k, v in os.environ.items() if k != 'PI_WEBUI_NAME'}, 'PI_ASSET_IMAGE':'ghcr.io/shkirmantsev/project-intelligence-assets@sha256:'+'1'*64, 'PI_ASSET_MANIFEST_SHA256':'2'*64},
                capture_output=True, text=True, check=True, timeout=30)
            ui = json.loads(result.stdout)['services']['open-webui']
            self.assertEqual(ui['environment']['WEBUI_NAME'], 'ProjectExpert - regression')

    def test_native_and_managed_capacity_admit_wider_chunks(self):
        from pi_platform.core.inference.launch import build_server_argv
        native = build_server_argv(model_path='model', projector_path='projector', alias='gemma')
        commands = {'native': native}
        for name in ('compose.accelerator.yaml', 'compose.vulkan.yaml', 'compose.cuda.yaml'):
            commands[name] = yaml.safe_load((BUNDLE / name).read_text())['services']['embeddings']['command']
        for name, command in commands.items():
            with self.subTest(launch=name):
                for flag in ('--ctx-size', '--batch-size', '--ubatch-size'):
                    capacity = int(command[command.index(flag) + 1])
                    self.assertGreater(capacity, 1049)
                    self.assertGreaterEqual(capacity, 4096)
                self.assertEqual(str(command[command.index('--parallel') + 1]), '1')

    def test_upgrade_keeps_env_and_backs_up_changed_templates(self):
        module = exporter()
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / 'kit'
            module.export(BUNDLE, dest)
            env = b'PI_CONTROL_PORT=8766\nPI_ACCELERATOR=cpu\n'
            (dest / 'deployment.env').write_bytes(env)
            (dest / 'compose.yaml').write_text('operator old compose')
            (dest / 'notes.txt').write_text('operator notes')
            module.export(BUNDLE, dest, upgrade=True)
            self.assertEqual((dest / 'deployment.env').read_bytes(), env)
            self.assertEqual((dest / 'compose.yaml').read_bytes(), (BUNDLE / 'compose.yaml').read_bytes())
            self.assertEqual((dest / 'notes.txt').read_text(), 'operator notes')
            backups = list((dest / '.kit-backups').glob('*/compose.yaml'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(), 'operator old compose')
            module.export(BUNDLE, dest, upgrade=True)
            self.assertEqual(len(list((dest / '.kit-backups').iterdir())), 1)

    def test_upgrade_refuses_managed_symlink_before_writing(self):
        module = exporter()
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / 'kit'
            module.export(BUNDLE, dest)
            (dest / 'compose.yaml').write_text('old compose')
            outside = Path(raw) / 'external'
            outside.write_text('keep external')
            (dest / 'Makefile').unlink()
            try:
                (dest / 'Makefile').symlink_to(outside)
            except OSError as exc:
                self.skipTest(f'Symlinks unavailable: {exc}')
            with self.assertRaises(ValueError):
                module.export(BUNDLE, dest, upgrade=True)
            self.assertEqual((dest / 'compose.yaml').read_text(), 'old compose')
            self.assertEqual(outside.read_text(), 'keep external')

    def test_exported_frontend_uses_internal_adapter_and_python_health(self):
        services = yaml.safe_load((BUNDLE / 'compose.yaml').read_text())['services']
        ui = services['open-webui']
        self.assertEqual(ui['profiles'], ['open-webui'])
        self.assertEqual(ui['environment']['OPENAI_API_BASE_URL'], 'http://production:8765/v1')
        self.assertIn('127.0.0.1', ui['ports'][0])
        probe = ui['healthcheck']['test']
        self.assertEqual(probe[:3], ['CMD', 'python', '-c'])
        status = {'status': True}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(status).encode())
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        code = probe[3].replace('http://127.0.0.1:8080/health', f'http://127.0.0.1:{server.server_port}/health')
        self.assertEqual(subprocess.run([sys.executable, '-c', code], capture_output=True).returncode, 0)
        status['status'] = False
        self.assertNotEqual(subprocess.run([sys.executable, '-c', code], capture_output=True).returncode, 0)

    def test_successful_retry_clears_failure_without_deleting_cache(self):
        from pi_platform.cli.main import _bootstrap_and_index_target
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.ports.retrieval.embedding_model import EmbeddingModelError
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {
                'PI_STARTUP_PROFILE': 'minimal', 'PI_EMBEDDING_MODEL': 'hashing',
                'PI_DENSE_INDEX': 'flat', 'PI_DOCLING_ENABLED': '0'}):
            target = Path(raw)
            (target / 'billing.md').write_text('Quasar invoices require evidence.')
            service, ready = build_ui_service(repo_root=target, defer_runtime=True)
            service._chat_connection.save({'base_url': 'http://localhost:1234/v1', 'model': 'keep-chat'})
            cache = target / '.project-intelligence-cache'
            with patch('pi_platform.core.retrieval.embedding_model.HashingEmbeddingModel.embed_request', side_effect=EmbeddingModelError('fixture embedding failure')):
                with self.assertRaisesRegex(RuntimeError, 'fixture embedding failure'):
                    _bootstrap_and_index_target(target, service=service, readiness=ready)
            self.assertFalse(ready.is_ready())
            self.assertIn('fixture embedding failure', json.loads((cache / 'readiness.json').read_text())['reason'])
            result = _bootstrap_and_index_target(target, service=service, readiness=ready)
            self.assertTrue(result['ready'])
            self.assertTrue(ready.is_ready())
            self.assertEqual(json.loads((cache / 'readiness.json').read_text())['reason'], '')
            self.assertEqual(service._chat_connection.public_settings()['model'], 'keep-chat')
