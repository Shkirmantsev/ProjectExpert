import os
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pi_platform.adapters.retrieval.llama_cpp_embedding_model import LlamaCppEmbeddingModel
from pi_platform.adapters.runtime.flat_dense_index import FlatDenseIndex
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
        with TemporaryDirectory() as root, patch.dict(os.environ, env, clear=True):
            primary = LlamaCppEmbeddingModel(device='cuda')
            profile = primary.profile()
            dense_index = FlatDenseIndex(
                embedding_profile_hash=profile.identity(),
                output_dimension=profile.output_dimension,
            )
            runtime = build_production_retrieval_runtime(
                cache_root=root, device='cuda', embedding_model=primary, dense_index=dense_index,
            )
            self.assertIs(runtime.embedding_model, primary)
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

    def test_ui_auto_uses_valid_fit_when_launcher_fit_is_malformed(self):
        from pi_platform.adapters.orchestration.managed_runtime import apply_selection

        def controller(method, body=None):
            state = dict(ready=True, generation='managed', backend='cuda', device='CUDA0',
                         devices='  CUDA0: NVIDIA GeForce')
            if method == 'PUT':
                self.assertEqual(body['device'], 'CUDA0')
                self.assertTrue(192 <= body['fit_target'] <= 512)
            return state

        env = {'PI_EMBED_POOL_PLAN': 'linux:cuda:CUDA0:', 'PI_INFERENCE_BACKEND': 'cuda',
               'PI_GPU_DEVICE': 'CUDA0', 'PI_RUNTIME_CONTROL_URL': 'http://fixture'}
        for value in ('bad-fit', '9999'):
            with self.subTest(value=value), TemporaryDirectory() as root, patch.dict(
                os.environ, dict(env, PI_EMBED_POOL_PRIMARY_FIT=value), clear=True,
            ):
                status = apply_selection(Path(root), 'gemma', 'auto', transport=controller,
                                         measure=lambda: self.fail('unexpected second query calibration'))
            self.assertEqual(status['backend'], 'cuda')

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

    def test_selected_single_worker_falls_back_on_invalid_vectors_or_identity_change(self):
        from dataclasses import replace
        from pi_platform.adapters.retrieval.managed_document_pool import ManagedDocumentPool, _ADMISSION_CACHE
        from pi_platform.ports.retrieval.embedding_model import EmbeddingRequest, EmbeddingRole
        from tests.test_multi_endpoint_embedding_model import MultiEndpointTests

        for failure in ('vector', 'identity'):
            with self.subTest(failure=failure), patch.dict(_ADMISSION_CACHE, clear=True):
                fixture = MultiEndpointTests()
                fixture.setUp()
                primary, worker = fixture.models
                baseline, candidate = fixture.endpoints
                calls = iter([candidate.identity_probe()] * 2 + [('replaced', 'pinned-model')])
                if failure == 'identity':
                    candidate = replace(candidate, identity_probe=lambda: next(calls))
                model = ManagedDocumentPool(primary, (baseline, candidate))
                signature = tuple(endpoint.signature() for endpoint in model.endpoints)
                _ADMISSION_CACHE[signature] = ((candidate.name,), None)
                requests = [EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT) for i in range(70)]
                invalid = [[0.] * primary.dimension()] * len(requests)
                output = invalid if failure == 'vector' else worker.embed_requests(requests)
                with patch.object(worker, 'embed_requests', return_value=output):
                    vectors = model.embed_requests(requests)
                self.assertEqual(primary.embed_request_calls, requests)
                self.assertEqual(vectors, [primary._deterministic_vector(req.text) for req in requests])
                self.assertEqual(model.status['state'], 'fallback')
                self.assertNotIn(signature, _ADMISSION_CACHE)

    def test_invalid_optional_benchmark_arguments_keep_primary(self):
        from pi_platform.adapters.retrieval.managed_document_pool import ManagedDocumentPool, _ADMISSION_CACHE
        from pi_platform.ports.retrieval.embedding_model import EmbeddingRequest, EmbeddingRole
        from tests.test_multi_endpoint_embedding_model import MultiEndpointTests

        fixture = MultiEndpointTests()
        fixture.setUp()
        primary = fixture.models[0]
        model = ManagedDocumentPool(primary, fixture.endpoints)
        requests = [EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT) for i in range(192)]
        with patch.dict(_ADMISSION_CACHE, clear=True), patch.object(model, 'measure', side_effect=ValueError('limits')):
            for _ in range(6):
                result = model.embed_requests(requests)
            self.assertFalse(_ADMISSION_CACHE)
        self.assertEqual(len(result), len(requests))
        self.assertEqual(model.status['state'], 'fallback')

    def test_partial_calibration_is_not_reused_by_the_next_job(self):
        from pi_platform.adapters.retrieval.managed_document_pool import ManagedDocumentPool, _ADMISSION_CACHE
        from pi_platform.ports.retrieval.embedding_model import EmbeddingRequest, EmbeddingRole
        from tests.test_multi_endpoint_embedding_model import MultiEndpointTests

        fixture = MultiEndpointTests()
        fixture.setUp()
        primary, optional = fixture.models
        candidate = fixture.endpoints[1].name
        requests = [EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT) for i in range(192)]
        with patch.dict(_ADMISSION_CACHE, clear=True):
            for rate, selected in (({'0': (1.,)*3}, '0'), ({'0': (1.,)*3, candidate: (2.,)*3}, candidate)):
                pool = ManagedDocumentPool(primary, fixture.endpoints)
                with patch.object(pool, 'measure', return_value=((selected,), None, {'standalone_per_second': rate})):
                    for _ in range(6):
                        pool.embed_requests(requests)
            self.assertEqual(optional.embed_request_calls, requests)
            self.assertEqual(pool.status['devices'], [candidate])

    def test_managed_identity_probe_reads_the_current_model_alias(self):
        from pi_platform.adapters.retrieval.managed_document_pool import configured_document_model
        from pi_platform.ports.retrieval.embedding_model import EmbeddingModelError

        env = {'PI_EMBED_POOL_PLAN': 'fixture', 'PI_INFERENCE_BACKEND': 'cpu',
               'PI_EMBED_POOL_CPU': 'primary', 'PI_EMBED_POOL_CUDA': 'http://embedding-cuda:8769'}
        with patch.dict(os.environ, env, clear=True):
            primary = LlamaCppEmbeddingModel()
            pool = configured_document_model(primary)
            worker = pool.endpoints[1]
            with patch.object(worker.model, '_request', side_effect=[
                {'data': [{'id': primary.runtime_alias}]},
                {'data': [{'id': 'replacement-model'}]},
            ]):
                self.assertEqual(worker.identity_probe()[1], primary.runtime_alias)
                with self.assertRaises(EmbeddingModelError):
                    worker.identity_probe()

    def test_ui_ignores_pool_status_for_a_previous_indexing_job(self):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import SqliteIngestionCache
        from pi_platform.adapters.ui.composition import PublishedRetrieval

        with TemporaryDirectory() as work:
            root = Path(work)
            state = root / 'ingestion.sqlite'
            SqliteIngestionCache(state, generation='old').close()
            SqliteIngestionCache(state, generation='active').close()
            retrieval = PublishedRetrieval(None, indexing_state_path=state)
            pool_status = {'state': 'active', 'devices': ['cpu', 'cuda', 'vulkan']}
            status_path = root / 'document-pool.json'
            status_path.write_text(json.dumps({**pool_status, 'job_id': 'old'}), encoding='utf-8')
            self.assertNotIn('execution', retrieval.stats())
            status_path.write_text(json.dumps({**pool_status, 'job_id': 'active'}), encoding='utf-8')
            self.assertEqual(retrieval.stats()['execution']['mode'], 'Multi-device')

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
elif 'up' in args and 'embedding-vulkan' in args and os.environ.get('FAIL_POOL') == '1':
    sys.exit(7)
elif 'down' in args and os.environ.get('FAIL_DOWN') == '1':
    sys.exit(8)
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

            marker = kit / 'accelerator' / 'embedding-pool.active'
            self.assertTrue(marker.exists())
            for model in ('gemma', 'gemma-torch'):
                with self.subTest(model=model):
                    marker.touch()
                    down_env = dict(env, PI_EMBEDDING_MODEL=model)
                    result = subprocess.run(['bash', str(kit / 'compose.sh'), 'down'],
                                            env=dict(down_env, FAIL_DOWN='1'), capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 8)
                    self.assertTrue(marker.exists())
                    result = subprocess.run(['bash', str(kit / 'compose.sh'), 'down'],
                                            env=down_env, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(marker.exists())
            calls.unlink()
            result = subprocess.run(['bash', str(kit / 'compose.sh'), 'up', '-d'],
                                    env=dict(env, FAIL_POOL='1'), capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())
            commands = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertTrue(any('stop' in args and 'embedding-vulkan' in args for args, _ in commands))
            self.assertEqual(commands[-1][1]['PI_EMBED_POOL_PLAN'], '')
