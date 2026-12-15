"""Regression evidence for bounded end-to-end embedding batches."""
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from pi_platform.adapters.retrieval.llama_cpp_embedding_model import LlamaCppEmbeddingModel, _BatchCapacityError
from pi_platform.adapters.runtime.sqlite_vector_record_store import SqliteVectorRecordStore, encode_vector_payload
from pi_platform.core.retrieval.semantic_index_service import SemanticIndexServiceError
from pi_platform.core.inference.stage_resources import StageResourceEvidence, StageResourcePlanner
from pi_platform.ports.retrieval.embedding_model import EmbeddingModelError
from pi_platform.ports.runtime.vector_record_store import VectorRecordStoreError
from tests.test_vector_record_store import _record, PROFILE_A, PROFILE_B
from tests import test_semantic_index_service as semantic_tests
from tests.test_semantic_index_service import _make_chunk
from tests.test_gguf_runtime import _models_response


class SemanticBatchTests(unittest.TestCase):
    setUp = semantic_tests.SemanticIndexServiceReuseTests.setUp
    def test_semantic_batch_rollout_flag_and_explicit_override(self):
        from pi_platform.core.retrieval.semantic_index_service import SemanticIndexService
        kwargs = dict(embedding_model=self.model, vector_record_store=self.store, dense_index=self.dense)
        with patch.dict('os.environ', {'PI_EMBED_BATCHING': '0'}):
            self.assertEqual(SemanticIndexService(**kwargs)._batch_size, 1)
            self.assertEqual(SemanticIndexService(**kwargs, batch_size=7)._batch_size, 7)
        with patch.dict('os.environ', {'PI_EMBED_BATCHING': '1'}):
            self.assertEqual(SemanticIndexService(**kwargs)._batch_size, 32)

    def test_only_misses_are_grouped_and_restart_reuses_committed_batches(self):
        chunks = [_make_chunk(str(i), f'text {i}') for i in range(5)]
        self.service._batch_size = 2
        original = self.model.embed_requests
        with patch.object(self.model, 'embed_requests', wraps=original) as embed:
            report = self.service.embed_active_chunks(chunks)
            self.assertEqual([len(call.args[0]) for call in embed.call_args_list], [2, 2, 1])
            self.assertEqual(report.embedded_count, 5)
        with patch.object(self.model, 'embed_requests', side_effect=AssertionError('cache hit embedded')):
            self.assertEqual(self.service.embed_active_chunks(chunks).reused_count, 5)

    def test_malformed_late_result_does_not_persist_partial_batch(self):
        self.service._batch_size = 32
        chunks = [_make_chunk('a', 'alpha'), _make_chunk('b', 'beta')]
        vector = self.model._deterministic_vector("alpha")
        with patch.object(self.model, 'embed_requests', return_value=[vector, [float('nan')] * 512]):
            with self.assertRaises(SemanticIndexServiceError):
                self.service.embed_active_chunks(chunks)
        self.assertEqual(self.store.stats()['records'], 0)
        self.assertEqual(self.dense.stats()['vectors'], 0)

    def test_cached_revision_and_normalization_must_match_profile(self):
        chunk = _make_chunk('a', 'alpha')
        self.service.embed_active_chunks([chunk])
        for changes in ({'model_revision': 'other'}, {'normalization': 'none'}):
            record = self.store.get('a', self.profile_hash)
            self.store.put(replace(record, **changes))
            self.assertEqual(self.service.embed_active_chunks([chunk]).embedded_count, 1)

    def test_progress_is_emitted_after_persistence_and_dense_insertion(self):
        chunks = [_make_chunk(str(i), f'text {i}') for i in range(3)]
        self.service._batch_size = 2
        progress = []
        def callback(completed, total):
            self.assertEqual(self.store.stats()['records'], completed)
            self.assertEqual(self.dense.stats()['vectors'], completed)
            progress.append((completed, total))
        self.service.set_progress_callback(callback)
        self.service.embed_active_chunks(chunks)
        self.assertEqual(progress, [(2, 3), (3, 3)])

    def test_failed_batch_does_not_advance_progress(self):
        progress = []
        self.service.set_progress_callback(lambda completed, total: progress.append((completed, total)))
        with patch.object(self.model, 'embed_requests', side_effect=EmbeddingModelError('fixture')):
            with self.assertRaises(SemanticIndexServiceError):
                self.service.embed_active_chunks([_make_chunk('a', 'alpha')])
        self.assertEqual(progress, [])

    def test_dense_candidate_writes_metadata_per_group(self):
        from pi_platform.adapters.runtime.usearch_dense_index import USearchDenseIndex
        from pi_platform.core.retrieval.semantic_index_service import SemanticIndexService
        with tempfile.TemporaryDirectory() as tmp:
            dense = USearchDenseIndex(embedding_profile_hash=self.profile_hash, cache_root=tmp,
                                      prefer_real=False)
            service = SemanticIndexService(embedding_model=self.model, vector_record_store=self.store,
                                           dense_index=dense, batch_size=32)
            with patch('os.replace', wraps=os.replace) as replace_file:
                service.embed_active_chunks([_make_chunk(str(i), f'text {i}') for i in range(64)])
                self.assertLessEqual(replace_file.call_count, 4)
            self.assertEqual(dense.stats()['vectors'], 64)
            self.assertEqual(dense.read_index_meta()['vector_count'], 64)

    def test_valid_native_generation_needs_no_dense_mutations(self):
        from types import SimpleNamespace
        from pi_platform.adapters.runtime.usearch_dense_index import USearchDenseIndex, is_real_usearch_available
        from pi_platform.core.orchestration.repository_indexing import _index_dense_generation
        from pi_platform.core.retrieval.semantic_index_service import SemanticIndexService

        if not is_real_usearch_available():
            self.skipTest('native USearch unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            def runtime():
                dense = USearchDenseIndex(embedding_profile_hash=self.profile_hash, cache_root=tmp,
                                          output_dimension=self.model.dimension())
                service = SemanticIndexService(embedding_model=self.model, vector_record_store=self.store,
                                               dense_index=dense)
                return SimpleNamespace(dense_index=dense, semantic_index_service=service,
                    embedding_profile_hash=self.profile_hash, embedding_model=self.model,
                    vector_record_store=self.store)

            chunks = [_make_chunk('a', 'alpha'), _make_chunk('b', 'beta')]
            cold = runtime()
            with patch.object(self.store, 'get_many', wraps=self.store.get_many) as lookup:
                self.assertFalse(_index_dense_generation(cold, chunks)[1])
            self.assertEqual(lookup.call_count, 1, 'cold build scanned the vector store twice')
            warm = runtime()
            with patch('os.replace', wraps=os.replace) as replace_file:
                report, loaded = _index_dense_generation(warm, chunks, restore_only=True)
            self.assertTrue(loaded)
            self.assertEqual((report.reused_count, report.embedded_count), (2, 0))
            self.assertEqual(replace_file.call_count, 0)
            self.assertEqual(warm.dense_index.query(self.model._deterministic_vector('alpha'))[0].chunkId, 'a')

    def test_corrupt_persisted_vector_is_recomputed(self):
        chunk = _make_chunk('a', 'alpha')
        self.service.embed_active_chunks([chunk])
        record = self.store.get('a', self.profile_hash)
        self.store.put(replace(record, vector_payload=encode_vector_payload([0.] * 512)))
        self.assertEqual(self.service.embed_active_chunks([chunk]).embedded_count, 1)


class SqliteBatchTests(unittest.TestCase):
    def test_bulk_lookup_bounded_and_profile_scoped_and_borrowed_transaction(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        store = SqliteVectorRecordStore(db)
        store.put_many([_record(str(i)) for i in range(1100)])
        store.put(_record('0', PROFILE_B))
        result = store.get_many([str(i) for i in range(1101)], PROFILE_A)
        self.assertEqual(len(result), 1100)
        self.assertEqual(result['0'].embedding_profile_hash, PROFILE_A)
        self.assertTrue(db.in_transaction)
        db.rollback()
        self.assertEqual(store.stats()['records'], 0)

    def test_failed_batch_rolls_back_without_touching_borrowed_work(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        store = SqliteVectorRecordStore(db)
        store.put(_record('prior'))
        db.execute("CREATE TRIGGER reject_bad BEFORE INSERT ON embeddings WHEN NEW.chunk_id = 'bad' BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        with self.assertRaises(VectorRecordStoreError):
            store.put_many([_record('good'), _record('bad')])
        self.assertEqual(list(store.get_many(['prior', 'good', 'bad'], PROFILE_A)), ['prior'])

    def test_owned_batch_is_durable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'vectors.sqlite')
            SqliteVectorRecordStore(db_path=path).put_many([_record('a'), _record('b')])
            self.assertEqual(len(SqliteVectorRecordStore(db_path=path).get_many(['a', 'b'], PROFILE_A)), 2)


class LlamaBatchTests(unittest.TestCase):
    def make(self, **kwargs):
        kwargs.setdefault("batch_size", 32)
        model = LlamaCppEmbeddingModel(**kwargs)
        calls = []
        def request(path, payload=None):
            if path == '/v1/models':
                return _models_response()
            calls.append(payload['input'])
            return {'data': [{'index': i, 'embedding': [i + 1.] * 768}
                             for i in reversed(range(len(payload['input'])))]}
        model._request = request
        return model, calls

    def test_batching_default_is_enabled_with_explicit_serial_rollback(self):
        with patch.dict('os.environ', {'PI_EMBED_BATCHING': '0'}):
            self.assertEqual(LlamaCppEmbeddingModel()._batch_size, 1)
        with patch.dict('os.environ', {'PI_EMBED_BATCHING': '1'}):
            self.assertEqual(LlamaCppEmbeddingModel()._batch_size, 32)
        with patch.dict('os.environ'):
            os.environ.pop('PI_EMBED_BATCHING', None)
            self.assertEqual(LlamaCppEmbeddingModel()._batch_size, 32)
        self.assertEqual(LlamaCppEmbeddingModel(batch_size=3)._batch_size, 3)

    def test_http_media_rejection_is_an_input_error_but_server_unavailability_is_not(self):
        import urllib.error
        from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError, EmbeddingInputError

        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'runtime-key'
            key.write_text('a' * 40)
            with patch.dict(os.environ, {'PI_LLAMA_AUTH': 'managed-token'}):
                model = LlamaCppEmbeddingModel(key_file=str(key))
            model._ready = True
            for status, expected in ((422, EmbeddingInputError), (503, EmbeddingEndpointError)):
                error = urllib.error.HTTPError('http://127.0.0.1:8769', status, 'fixture', {}, None)
                with patch('urllib.request.OpenerDirector.open', side_effect=error):
                    with self.assertRaises(expected):
                        model._embed_group([{'content': [{'type': 'image_url'}]}])
                self.assertEqual(model._ready, status == 422)

    def test_media_requests_do_not_fragment_text_batches_and_order_is_preserved(self):
        from pi_platform.ports.retrieval.embedding_model import EmbeddingRequest, EmbeddingRole

        model, calls = self.make(batch_size=3)
        requests = [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in ('a', 'b', 'c', 'd')]
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'fixture.png'
            image.write_bytes(b'fixture')
            requests.insert(1, EmbeddingRequest('image', EmbeddingRole.DOCUMENT, image_path=str(image)))
            model._modalities = frozenset({'text', 'image'})
            self.assertEqual(len(model.embed_requests(requests)), 5)
        self.assertEqual([len(batch) for batch in calls if isinstance(batch[0], str)], [3, 1])

    def test_text_batch_respects_item_and_prompted_token_budgets(self):
        model, calls = self.make(batch_size=3, max_batch_tokens=4, token_counter=lambda text: 2)
        self.assertEqual(len(model.embed_batch(['a', 'b', 'c', 'd', 'e'])), 5)
        self.assertEqual([len(batch) for batch in calls], [2, 2, 1])

    def test_overlong_single_input_fails_explicitly_without_transport(self):
        model, calls = self.make(max_input_tokens=3, token_counter=lambda text: 4)
        with self.assertRaisesRegex(EmbeddingModelError, 'smaller segments'):
            model.embed_batch(['a'])
        self.assertEqual(calls, [])

    def test_byte_upper_bound_uses_runtime_tokens_before_rejecting_wide_text(self):
        model, calls = self.make(max_input_tokens=32, max_batch_tokens=32)
        original = model._request
        prompted = []
        def request(path, payload=None):
            if path == '/tokenize':
                prompted.append(payload)
                return {'tokens': [1] * 20}
            return original(path, payload)
        model._request = request
        self.assertEqual(len(model.embed_batch(['ledger ' * 20, 'x'])), 2)
        self.assertEqual(prompted, [{'content': 'title: none | text: ' + 'ledger ' * 20,
                                    'add_special': True}])
        self.assertEqual([len(batch) for batch in calls], [1, 1])

    def test_runtime_token_limit_still_rejects_oversized_input(self):
        model, calls = self.make(max_input_tokens=32)
        original = model._request
        model._request = lambda path, payload=None: (
            {'tokens': [1] * 33} if path == '/tokenize' else original(path, payload))
        with self.assertRaisesRegex(EmbeddingModelError, 'smaller segments'):
            model.embed_batch(['ledger ' * 20])
        self.assertEqual(calls, [])

    def test_invalid_runtime_token_response_fails_closed(self):
        for result in ({}, {'tokens': []}, {'tokens': 'fake'}, {'tokens': [True]}):
            model, calls = self.make(max_input_tokens=1)
            model._modalities = frozenset({'text'})
            model._request = lambda *args: result
            with self.subTest(result=result), self.assertRaisesRegex(EmbeddingModelError, 'token'):
                model.embed_batch(['ledger'])
            self.assertEqual(calls, [])

    def test_duplicate_response_indices_are_rejected(self):
        model, calls = self.make()
        model._modalities = frozenset({'text'})
        model._request = lambda *args: {'data': [{'index': 0, 'embedding': [1.] * 768}] * 2}
        with self.assertRaises(EmbeddingModelError):
            model.embed_batch(['a', 'b'])

    def test_capacity_errors_split_batches_without_changing_order(self):
        model, calls = self.make()
        original = model._request
        def request(path, payload=None):
            if path == '/v1/embeddings' and len(payload['input']) > 1:
                raise _BatchCapacityError('fixture capacity')
            return original(path, payload)
        model._request = request
        self.assertEqual(len(model.embed_batch(['a', 'b', 'c'])), 3)
        self.assertEqual([batch[0] for batch in calls], ['title: none | text: a', 'title: none | text: b', 'title: none | text: c'])


class StageResourceTests(unittest.TestCase):
    def item(self, backend, values, stage='embedding', **kwargs):
        return StageResourceEvidence(stage, backend, 'runtime', 'workload', tuple(values), **kwargs)

    def select(self, items, stage='embedding'):
        return StageResourcePlanner().select(stage, items, runtime_identity='runtime', workload_identity='workload')

    def test_two_percent_gain_wins_without_artificial_threshold(self):
        decision = self.select([self.item('cpu', [100] * 3), self.item('cuda', [102] * 3)])
        self.assertEqual((decision.backend, decision.evidence_state), ('cuda', 'measured'))

    def test_overlapping_samples_report_inconclusive_and_prefer_accelerator(self):
        decision = self.select([self.item('cpu', [100, 103, 100]), self.item('cuda', [101, 102, 103])])
        self.assertEqual((decision.backend, decision.evidence_state), ('cuda', 'inconclusive'))

    def test_stage_quality_memory_and_device_gates(self):
        decision = self.select([
            self.item('cuda', [500] * 3, quality_validated=False),
            self.item('vulkan', [500] * 3, memory_admitted=False),
            self.item('hybrid', [500] * 3, physical_devices=('gpu0', 'gpu0')),
            self.item('cpu', [100] * 3), self.item('cuda', [900] * 3, stage='pdf'),
        ])
        self.assertEqual(decision.backend, 'cpu')
        self.assertEqual(len(decision.rejected), 3)

    def test_invalid_or_stale_measurements_do_not_select_a_gpu(self):
        decision = self.select([self.item('cuda', [float('nan')] * 3),
                                replace(self.item('vulkan', [200] * 3), runtime_identity='old')])
        self.assertEqual((decision.backend, decision.evidence_state), ('cpu', 'unavailable'))
