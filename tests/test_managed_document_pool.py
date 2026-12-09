import os
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pi_platform.adapters.retrieval.llama_cpp_embedding_model import LlamaCppEmbeddingModel
from pi_platform.core.orchestration.retrieval_composition import build_production_retrieval_runtime
from pi_platform.adapters.ui.execution_status import document_execution_status


class ManagedDocumentPoolTests(unittest.TestCase):
    def test_production_composition_keeps_queries_on_primary_and_feeds_wide_document_windows(self):
        env = {
            'PI_EMBED_POOL_CPU': 'http://embedding-cpu:8769',
            'PI_EMBED_POOL_CUDA': 'primary',
            'PI_EMBED_POOL_VULKAN': 'http://embedding-vulkan:8769',
            'PI_EMBED_POOL_PLAN': 'test-topology',
            'PI_INFERENCE_BACKEND': 'cuda',
        }
        with patch.dict(os.environ, env, clear=True):
            runtime = build_production_retrieval_runtime(device='cuda')
        self.assertIsInstance(runtime.embedding_model, LlamaCppEmbeddingModel)
        self.assertEqual(runtime.semantic_index_service.document_work_window, 192)

    def test_effective_mode_names_independent_document_workers(self):
        primary = {'mode': 'Hybrid', 'backend': 'cuda', 'requested_device': 'auto',
                   'source': 'fixture', 'reason': 'primary'}
        result = document_execution_status(primary, {'state': 'active', 'devices': ['cpu', 'cuda', 'vulkan']})
        self.assertEqual(result['mode'], 'Multi-device')
        self.assertEqual(result['requested_device'], 'auto')
        self.assertEqual(result['devices'], ['CPU', 'CUDA', 'Vulkan'])
        self.assertEqual(result['primary_mode'], 'Hybrid')

    def test_degraded_pool_keeps_primary_label(self):
        primary = {'mode': 'CPU', 'backend': 'cpu'}
        result = document_execution_status(primary, {'state': 'degraded', 'devices': ['cpu']})
        self.assertEqual(result['mode'], 'CPU')

    def test_ui_auto_preserves_launcher_primary_when_it_owns_a_document_pool(self):
        from pi_platform.adapters.orchestration.managed_runtime import apply_selection

        calls = []

        def controller(method, body=None):
            calls.append((method, body))
            return dict(ready=True, generation='managed', backend='vulkan',
                        device='Vulkan0' if body is None else body['device'],
                        devices='  Vulkan0: Intel Iris Xe, device type: INTEGRATED_GPU')

        env = {'PI_EMBED_POOL_PLAN': 'linux:cpu:CUDA0:Vulkan0', 'PI_INFERENCE_BACKEND': 'cpu',
               'PI_GPU_DEVICE': 'none', 'PI_RUNTIME_CONTROL_URL': 'http://fixture'}
        with TemporaryDirectory() as root, patch.dict(os.environ, env, clear=True):
            status = apply_selection(Path(root), 'gemma', 'auto', transport=controller,
                                     measure=lambda: self.fail('unexpected second query calibration'))
        self.assertEqual(status['backend'], 'cpu')
        self.assertEqual(calls, [('GET', None), ('PUT', {'device': 'none', 'fit_target': 192})])

    def test_small_document_updates_never_time_the_optional_workers(self):
        from pi_platform.adapters.retrieval.managed_document_pool import ManagedDocumentPool
        from tests.test_multi_endpoint_embedding_model import MultiEndpointTests
        from pi_platform.ports.retrieval.embedding_model import EmbeddingRequest, EmbeddingRole

        fixture = MultiEndpointTests()
        fixture.setUp()
        model = ManagedDocumentPool(fixture.models[0], fixture.endpoints)
        requests = [EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT) for i in range(100)]
        with patch.object(model, 'measure', side_effect=AssertionError('small update benchmarked')):
            result = model.embed_requests(requests)
        self.assertEqual(len(result), 100)
        self.assertEqual(len(fixture.models[0].embed_request_calls), 100)
        self.assertEqual(fixture.models[1].embed_request_calls, [])

    @unittest.skipUnless(os.name != 'nt' and shutil.which('docker'), 'Compose render fixture')
    def test_auxiliary_linux_and_native_windows_topologies_are_optional(self):
        kit = Path(__file__).resolve().parents[1] / 'distribution' / 'deployment'
        env = {**os.environ, 'PI_ASSET_MANIFEST_SHA256': '1' * 64, 'PI_ASSET_IMAGE': 'unused',
               'PI_EMBED_POOL_CUDA_DEVICE': 'CUDA0', 'PI_EMBED_POOL_VULKAN_DEVICE': 'Vulkan1'}
        for overlays in [
            ('compose.accelerator.yaml', 'compose.cuda.yaml', 'compose.embedding-pool.yaml'),
            ('compose.windows-gpu.yaml', 'compose.embedding-pool.yaml', 'compose.embedding-pool-native.yaml'),
        ]:
            with self.subTest(overlays=overlays):
                args = ['docker', 'compose', '-f', 'compose.yaml']
                for filename in overlays:
                    args += ['-f', filename]
                result = subprocess.run(args + ['--profile', 'embedding-pool', 'config', '--format', 'json'],
                                        cwd=kit, env=env, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                services = json.loads(result.stdout)['services']
                for name in ('embedding-cpu', 'embedding-cuda', 'embedding-vulkan'):
                    worker = services[name]
                    self.assertNotIn(name, services['production']['depends_on'])
                    self.assertFalse(worker.get('ports'))
                    self.assertEqual(worker['environment']['PI_RUNTIME_FIXED_WORKER'], '1')
                self.assertEqual(services['embedding-vulkan']['environment']['PI_RUNTIME_INITIAL_DEVICE'], 'Vulkan1')

    @unittest.skipUnless(os.name != 'nt' and shutil.which('bash'), 'Bash launcher fixture')
    def test_linux_auto_starts_cpu_and_distinct_integrated_gpu_beside_cuda(self):
        source = Path(__file__).resolve().parents[1] / 'distribution' / 'deployment'
        with TemporaryDirectory() as work:
            root = Path(work)
            kit = root / 'kit'
            shutil.copytree(source, kit)
            hints = root / 'hints.sh'
            hints.write_text('''function [() {
  case "$*" in "-d /dev/dri ]") return 0;; "! -d /dev/dri ]") return 1;; esac
  builtin [ "$@"
}
''', encoding='utf-8')
            smi = root / 'nvidia-smi'
            smi.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            smi.chmod(0o755)
            docker = root / 'docker'
            docker.write_text("""#!/usr/bin/env python3
import base64, json, os, sys
args = sys.argv[1:]
with open(os.environ['CALLS'], 'a', encoding='utf-8') as output:
    output.write(json.dumps([args, {k: v for k, v in os.environ.items() if k.startswith('PI_EMBED_POOL_')}]) + '\\n')
if '--list-devices' in args:
    if 'compose.cuda.yaml' in args:
        print('  CUDA0: NVIDIA GeForce')
    elif 'compose.vulkan.yaml' in args:
        print('  Vulkan0: NVIDIA GeForce, device type: DISCRETE_GPU')
        print('  Vulkan1: Intel Iris Xe, device type: INTEGRATED_GPU')
elif '--evidence-b64' in args:
    evidence = json.loads(base64.b64decode(args[args.index('--evidence-b64') + 1]))
    backend = evidence['candidates'][0]['backend']
    device = {'cuda':'CUDA0', 'vulkan':'Vulkan0', 'cpu':''}[backend]
    print(json.dumps(dict(ok=True, backend=backend, device=device, fit_target_mib=192), indent=2))
elif 'benchmark' in args:
    print(json.dumps({'median_ms': 10 if 'compose.cuda.yaml' in args else 20}, indent=2))
""", encoding='utf-8')
            docker.chmod(0o755)
            calls = root / 'calls.jsonl'
            env = {**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                   'BASH_ENV': str(hints), 'CALLS': str(calls), 'PI_HOST_CA_MODE': 'off',
                   'PI_WORKSPACE_MODE': 'bind', 'PI_ACCELERATOR': 'auto'}
            result = subprocess.run(['bash', str(kit / 'compose.sh'), 'up', '-d'], env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertTrue(any('embedding-vulkan' in args for args, _ in commands),
                            (result.stdout, result.stderr, commands))
            worker_args, workers = next((args, values) for args, values in commands if 'embedding-vulkan' in args)
            self.assertIn('embedding-cpu', worker_args)
            self.assertNotIn('embedding-cuda', worker_args)
            self.assertEqual(workers['PI_EMBED_POOL_CUDA'], 'primary')
            self.assertEqual(workers['PI_EMBED_POOL_VULKAN_DEVICE'], 'Vulkan1')
            self.assertEqual(commands[-1][1]['PI_EMBED_POOL_VULKAN'], 'http://embedding-vulkan:8769')
