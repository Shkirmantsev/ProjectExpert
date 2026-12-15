"""Public coordinator contracts across interruption, metadata and migration."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from pi_platform.core.control.retrieval_settings import RetrievalSettings
from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery
from pi_platform.core.orchestration.repository_indexing import index_repository
from pi_platform.adapters.runtime.sqlite_ingestion_cache import candidate_publication, indexing_progress
from pi_platform.ports.retrieval.multi_stage_retrieval import RetrievalQuery


class ResumableRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / '.project-intelligence-cache'
        env = patch.dict(os.environ, {'PI_STARTUP_PROFILE': 'minimal', 'PI_EMBEDDING_MODEL': 'hashing',
            'PI_DENSE_INDEX': 'flat', 'PI_DOCLING_ENABLED': '0', 'PI_INDEX_ENGINE': 'resumable',
            'PI_INDEX_PARALLEL': '1', 'PI_EMBED_BATCHING': '1'})
        env.start()
        self.addCleanup(env.stop)
        (self.root / 'billing.md').write_text('# Billing\nRefund customer payments safely\n')
        (self.root / 'shipping.md').write_text('# Shipping\nParcel dispatch tracking\n')

    def build(self, inventory=None):
        return index_repository(target=self.root, cache_root=self.cache,
            inventory=inventory or RepositorySourceDiscovery().discover(self.root),
            previous_inventory=None, settings=RetrievalSettings())

    def test_pdf_and_regular_parsing_overlap_and_share_cancellation(self):
        from threading import Barrier
        from types import SimpleNamespace
        from pi_platform.core.orchestration import repository_indexing as indexing

        barrier = Barrier(2)
        regular_report = SimpleNamespace(error_category='internal_error')
        pdf_report = SimpleNamespace(error_category=None)
        regular_tokens = []

        def regular(token):
            regular_tokens.append(token)
            barrier.wait(timeout=5)
            return (regular_report,)

        def pdf(token):
            barrier.wait(timeout=5)
            self.assertIs(token, regular_tokens[0])
            self.assertTrue(token.event.wait(timeout=5))
            return (pdf_report,)

        self.assertEqual(indexing._parse_source_groups(regular, pdf), ((regular_report,), (pdf_report,)))

    def test_document_embeddings_are_durable_before_the_last_parser_finishes(self):
        from threading import Event
        from pi_platform.adapters.markdown.markdown_adapter import MarkdownAdapter
        from pi_platform.core.orchestration import repository_indexing as indexing
        embedding_started = Event()
        build = indexing.build_production_retrieval_runtime
        parse = MarkdownAdapter.parse

        def fake_runtime(**options):
            runtime = build(**{**options, 'startup_profile': 'minimal', 'embedding_alias': 'hashing'})
            prewarm = runtime.semantic_index_service.warm_document_vectors

            def observe(chunks, **options):
                self.assertEqual(runtime.dense_index.stats()['vectors'], 0)
                count = prewarm(chunks, **options)
                self.assertGreater(count, 0)
                embedding_started.set()
                return count

            runtime.semantic_index_service.warm_document_vectors = observe
            return runtime

        def gated_parse(adapter, source, context):
            if source.id == 'repo:billing.md':
                self.assertTrue(embedding_started.wait(timeout=5))
            return parse(adapter, source, context)

        with patch.dict(os.environ, {'PI_STARTUP_PROFILE': 'production', 'PI_EMBEDDING_MODEL': 'gemma', 'PI_DENSE_INDEX': 'usearch'}), \
                patch.object(indexing, 'build_production_retrieval_runtime', side_effect=fake_runtime), \
                patch.object(MarkdownAdapter, 'parse', gated_parse), \
                patch('pi_platform.adapters.runtime.host_resources.parse_worker_budget', return_value=2):
            candidate = self.build()
        self.assertGreater(candidate.extra['prewarmed_vectors'], 0)
        serial = self.build()
        self.assertEqual(candidate.extra['source_generation'], serial.extra['source_generation'])
        self.assertEqual(candidate.extra['indexing_report'].expected_vector_count,
                         serial.extra['indexing_report'].expected_vector_count)

    def test_fresh_fallback_defaults_build_resumable_without_flags(self):
        for key in ('PI_INDEX_ENGINE', 'PI_INDEX_PARALLEL', 'PI_EMBED_BATCHING'):
            os.environ.pop(key, None)
        runtime = self.build()
        self.assertTrue((self.cache / 'indexing-state.sqlite').is_file())
        self.assertFalse((self.cache / 'ingestion.json').exists())
        self.assertTrue(runtime.extra['chunk_ids'])
        self.assertEqual(indexing_progress(self.cache / 'indexing-state.sqlite')['state'], 'ready')
        from pi_platform.adapters.ui.composition import PublishedRetrieval
        published = PublishedRetrieval(None)
        published.runtime = runtime
        self.assertEqual(published.stats()['index_engine'], 'resumable')

    def test_dense_failure_does_not_lose_completed_parsing(self):
        with patch('pi_platform.core.orchestration.repository_indexing._index_dense_generation',
                   side_effect=RuntimeError('model interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'model interrupted'):
                self.build()
        self.assertEqual(indexing_progress(self.cache / 'indexing-state.sqlite')['state'], 'failed')
        with patch('pi_platform.adapters.markdown.markdown_adapter.MarkdownAdapter.parse',
                   side_effect=AssertionError('completed source reparsed')):
            runtime = self.build()
        self.assertTrue(runtime.extra['chunk_ids'])
        self.assertFalse((self.cache / 'ingestion.json').exists())
        self.assertEqual(indexing_progress(self.cache / 'indexing-state.sqlite')['state'], 'ready')

    def test_metadata_change_updates_canonical_projection_without_address_collision(self):
        first = self.build()
        inventory = RepositorySourceDiscovery().discover(self.root)
        changed = replace(inventory, entries=tuple(replace(e, policy='LOCAL_ONLY') for e in inventory.entries))
        second = self.build(changed)
        self.assertEqual(first.extra['chunk_ids'], second.extra['chunk_ids'])
        self.assertTrue(all(hit.metadata.policy == 'LOCAL_ONLY' for hit in second.extra['chunk_catalog'].values()))
        source_stage = next(stage for stage in indexing_progress(self.cache / 'indexing-state.sqlite')['stages'] if stage['stage'] == 'sources')
        self.assertEqual(source_stage['degraded_items'], 0)  # Privacy policy is not parser degradation.
        self.assertTrue(all(hit.metadata.policy != 'LOCAL_ONLY' for hit in first.extra['chunk_catalog'].values()))

    def test_legacy_migration_equivalent_and_preserves_original(self):
        inventory = RepositorySourceDiscovery().discover(self.root)
        with patch.dict(os.environ, {'PI_INDEX_ENGINE': 'legacy'}):
            legacy = self.build(inventory)
        old = (self.cache / 'ingestion.json').read_bytes()
        migrated = self.build(inventory)
        self.assertEqual((self.cache / 'ingestion.json').read_bytes(), old)
        self.assertEqual((self.cache / 'ingestion.pre-resumable.json').read_bytes(), old)
        self.assertEqual(migrated.extra['chunk_ids'], legacy.extra['chunk_ids'])
        self.assertEqual(migrated.extra['source_generation'], legacy.extra['source_generation'])
        self.assertEqual(migrated.extra['source_inventory'], legacy.extra['source_inventory'])
        self.assertEqual(migrated.extra['indexing_report'].embedded_count, 0)
        self.assertEqual(migrated.extra['chunk_catalog'], legacy.extra['chunk_catalog'])

    def test_failed_candidate_does_not_damage_prior_queries(self):
        runtime = self.build()
        expected = runtime.multi_stage_retrieval.retrieve(RetrievalQuery('refund')).hits
        self.assertTrue(expected)
        (self.root / 'billing.md').write_bytes(b'\x00binary')
        with self.assertRaisesRegex(RuntimeError, 'Incomplete ingestion'):
            self.build()
        self.assertEqual(runtime.multi_stage_retrieval.retrieve(RetrievalQuery('refund')).hits, expected)

    def test_changed_and_deleted_sources_are_absent_from_candidate(self):
        old = self.build()
        previous = {cid for cid, hit in old.extra['chunk_catalog'].items() if hit.metadata.sourcePath == 'shipping.md'}
        (self.root / 'shipping.md').unlink()
        (self.root / 'billing.md').write_text('# Billing\nAn entirely different voucher\n')
        new = self.build()
        self.assertFalse(previous & set(new.extra['chunk_ids']))
        self.assertFalse(new.multi_stage_retrieval.retrieve(RetrievalQuery('parcel')).hits)

    def test_empty_image_is_a_terminal_source_skip(self):
        from pi_platform.core.ingest.failures import CandidateIndexingError
        from pi_platform.core.orchestration import repository_indexing

        (self.root / 'empty.png').touch()
        build_runtime = repository_indexing.build_production_retrieval_runtime

        def build_without_model_assets(**options):
            self.assertEqual(options['embedding_alias'], 'gemma')
            return build_runtime(**{**options, 'embedding_alias': 'hashing'})

        with patch.dict(os.environ, {'PI_EMBEDDING_MODEL': 'gemma'}), patch.object(
                repository_indexing, 'build_production_retrieval_runtime',
                side_effect=build_without_model_assets):
            with patch.dict(os.environ, {'PI_INDEX_REQUIRE_COMPLETE': '0'}):
                candidate = self.build()
                with candidate_publication(self.cache, candidate):
                    pass
            self.assertEqual(candidate.extra['source_coverage'], {'eligible': 3, 'indexed': 2, 'skipped': 1})
            self.assertEqual(candidate.extra['source_failures'][0]['category'], 'invalid_media')
            self.assertNotIn('empty.png', {hit.metadata.sourcePath
                                          for hit in candidate.extra['chunk_catalog'].values()})
            with patch.dict(os.environ, {'PI_INDEX_REQUIRE_COMPLETE': '1'}):
                with self.assertRaises(CandidateIndexingError) as failure:
                    self.build()
            self.assertEqual(failure.exception.categories, {'invalid_media': 1})

    def test_corrupt_image_is_skipped_before_it_reaches_the_embedding_batch(self):
        from PIL import Image
        from pi_platform.core.orchestration import repository_indexing

        broken = self.root / 'corrupt.png'
        broken.write_bytes(b'\x89PNG\r\n\x1a\ntruncated image')
        Image.new('RGB', (1, 1), 'green').save(self.root / 'valid.png')
        build_runtime = repository_indexing.build_production_retrieval_runtime

        def build_without_model_assets(**options):
            return build_runtime(**{**options, 'embedding_alias': 'hashing'})

        with patch.dict(os.environ, {'PI_EMBEDDING_MODEL': 'gemma', 'PI_INDEX_REQUIRE_COMPLETE': '0'}), patch.object(
                repository_indexing, 'build_production_retrieval_runtime', side_effect=build_without_model_assets):
            index = self.build()
            self.assertEqual(index.extra['source_coverage'], {'eligible': 4, 'indexed': 3, 'skipped': 1})
            self.assertEqual(index.extra['source_failures'][0]['category'], 'invalid_media')
            self.assertIn('valid.png', {hit.metadata.sourcePath for hit in index.extra['chunk_catalog'].values()})
            Image.new('RGB', (1, 1), 'red').save(broken)
            repaired = self.build()
            self.assertEqual(repaired.extra['source_coverage']['skipped'], 0)
            self.assertEqual(repaired.extra['indexing_report'].embedded_count, 1)

    def test_runtime_media_rejection_updates_all_candidate_search_channels(self):
        from PIL import Image
        from pi_platform.core.ingest.failures import CandidateIndexingError
        from pi_platform.core.orchestration import repository_indexing
        from pi_platform.ports.retrieval.embedding_model import EmbeddingInputError
        from pi_platform.ports.retrieval.multi_stage_retrieval import RetrievalQuery
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import candidate_publication

        Image.new('RGB', (1, 1), 'green').save(self.root / 'good.png')
        Image.new('RGB', (1, 1), 'red').save(self.root / 'bad.png')
        build_runtime = repository_indexing.build_production_retrieval_runtime

        def build_without_model_assets(**options):
            runtime = build_runtime(**{**options, 'embedding_alias': 'hashing'})
            original = runtime.embedding_model.embed_requests

            def embed(requests):
                if any(request.image_path and Path(request.image_path).name == 'bad.png' for request in requests):
                    raise EmbeddingInputError('runtime rejected media')
                return original(requests)

            runtime.embedding_model.embed_requests = embed
            return runtime

        with patch.dict(os.environ, {'PI_EMBEDDING_MODEL': 'gemma'}), patch.object(
                repository_indexing, 'build_production_retrieval_runtime', side_effect=build_without_model_assets):
            with patch.dict(os.environ, {'PI_INDEX_REQUIRE_COMPLETE': '1'}):
                with self.assertRaises(CandidateIndexingError) as failure:
                    self.build()
                self.assertEqual(failure.exception.categories, {'invalid_media': 1})
            with patch.dict(os.environ, {'PI_INDEX_REQUIRE_COMPLETE': '0'}):
                candidate = self.build()
                with candidate_publication(self.cache, candidate):
                    pass
            self.assertEqual(candidate.extra['source_coverage'], {'eligible': 4, 'indexed': 3, 'skipped': 1})
            self.assertFalse(candidate.exact_lookup.query('bad', top_k=10))
            self.assertTrue(candidate.exact_lookup.query('good', top_k=10))
            results = candidate.multi_stage_retrieval.retrieve(RetrievalQuery(text='bad'))
            self.assertNotIn('bad.png', {hit.metadata.sourcePath for hit in results.hits})

    def test_unsupported_image_blocks_complete_candidate(self):
        (self.root / 'photo.png').write_bytes(b'pixels')
        with self.assertRaisesRegex(RuntimeError, 'Incomplete ingestion'):
            self.build()

    def test_new_builder_fences_prior_candidate_before_publication(self):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import candidate_publication, IndexingStateError
        old = self.build()
        new = self.build()
        with self.assertRaisesRegex(IndexingStateError, 'Stale'):
            with candidate_publication(self.cache, old):
                self.fail('stale publication entered')
        with candidate_publication(self.cache, new):
            pass
        self.assertEqual(indexing_progress(self.cache / 'indexing-state.sqlite')['state'], 'published')

    def test_artifact_mutation_blocks_publication_and_active_pointer_is_retained(self):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import candidate_publication, IndexingStateError
        from contextlib import closing
        first = self.build()
        with candidate_publication(self.cache, first):
            pass
        second = self.build()
        with closing(sqlite3.connect(self.cache / 'indexing-state.sqlite')) as db:
            relative = db.execute("SELECT relative_path FROM artifact_manifests WHERE generation=? AND artifact_name='exact'",
                                  (second.extra['index_job_id'],)).fetchone()[0]
        path = self.cache / relative
        original = path.read_bytes()
        try:
            path.write_bytes(b'damaged')
            with self.assertRaisesRegex(IndexingStateError, 'artifact checksum'):
                with candidate_publication(self.cache, second):
                    self.fail('damaged candidate published')
        finally:
            path.write_bytes(original)
        with closing(sqlite3.connect(self.cache / 'indexing-state.sqlite')) as db:
            self.assertEqual(db.execute("SELECT value FROM schema_meta WHERE key='active_job'").fetchone()[0], first.extra['index_job_id'])
        with candidate_publication(self.cache, second):
            pass
        with closing(sqlite3.connect(self.cache / 'indexing-state.sqlite')) as db:
            self.assertEqual(db.execute("SELECT value FROM schema_meta WHERE key='previous_job'").fetchone()[0], first.extra['index_job_id'])

    def test_failed_caller_publication_retains_prepared_intent(self):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import candidate_publication
        from contextlib import closing
        runtime = self.build()
        with self.assertRaisesRegex(OSError, 'snapshot commit failure'):
            with candidate_publication(self.cache, runtime):
                raise OSError('snapshot commit failure')
        with closing(sqlite3.connect(self.cache / 'indexing-state.sqlite')) as db:
            self.assertEqual(db.execute('SELECT state FROM publication_intents WHERE job_id=?',
                (runtime.extra['index_job_id'],)).fetchone()[0], 'prepared')
        with candidate_publication(self.cache, runtime):
            pass
        with closing(sqlite3.connect(self.cache / 'indexing-state.sqlite')) as db:
            self.assertEqual(db.execute('SELECT state FROM publication_intents WHERE job_id=?',
                (runtime.extra['index_job_id'],)).fetchone()[0], 'committed')

    def test_status_available_before_first_publication(self):
        self.build()
        from pi_platform.adapters.ui.composition import PublishedRetrieval
        status = PublishedRetrieval(None, indexing_state_path=self.cache / 'indexing-state.sqlite').stats()
        self.assertEqual(status['indexing_progress']['state'], 'ready')
        self.assertIn('sources', {s['stage'] for s in status['indexing_progress']['stages']})

    def test_validate_image_rejects_oversized_image_before_embedding(self):
        from unittest.mock import patch
        from PIL import Image
        from pi_platform.adapters.sync.portable_media import validate_image
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / 'tiny.png'
            Image.new('RGB', (4, 4), color='white').save(img)
            self.assertTrue(validate_image(img))
            with patch('pi_platform.adapters.retrieval.llama_cpp_embedding_model.MAX_IMAGE_BYTES', 10):
                self.assertFalse(validate_image(img))


class ParseCompletionOrderTests(unittest.TestCase):
    def test_fast_parse_releases_slot_without_reordering_reports(self):
        from contextlib import nullcontext
        from threading import Event
        from types import SimpleNamespace
        from pi_platform.adapters.ingest.local_pipeline_driver import LocalPipelineDriver

        third_started = Event()

        def run(source, *_args, **_kwargs):
            if source.number == 0:
                self.assertTrue(third_started.wait(3))
            if source.number == 2:
                third_started.set()
            return SimpleNamespace(error_category=None, number=source.number)

        driver = SimpleNamespace(
            parse_workers=2, _parallel_safe=True, _cache=SimpleNamespace(source_buffer=True),
            memory_probe=lambda: 100, memory_target_percent=90, worker_peak_estimator=lambda _: 10,
            resource_pool=SimpleNamespace(capacity=2, acquire=lambda _: nullcontext()), run=run,
        )
        sources = [SimpleNamespace(family="java_source", number=i) for i in range(3)]
        reports = LocalPipelineDriver.run_many(driver, sources, None)
        self.assertEqual([report.number for report in reports], [0, 1, 2])
        self.assertLessEqual(driver.last_admission["peak_pending_workers"], 2)

    def test_java_worker_crash_does_not_repeat_the_bundled_version_probe(self):
        from subprocess import CompletedProcess
        from pi_platform.adapters.java.parser_subprocess import TreeSitterJavaSubprocess
        from pi_platform.ports.ingest.java_parser import JavaParseRequest, JavaParserCorruptOutput

        parser = TreeSitterJavaSubprocess()
        version = {"parser_version": parser.parser_version, "binding_version": sorted(parser._binding_versions)[0]}
        healthy = {**version, "entities": []}
        responses = [
            CompletedProcess([], 0, stdout=json.dumps(version)),
            CompletedProcess([], -11, stdout=""),
            CompletedProcess([], 0, stdout=json.dumps(healthy)),
        ]
        with patch.object(parser, "_run", side_effect=responses) as run:
            with self.assertRaisesRegex(JavaParserCorruptOutput, "exit_code=-11"):
                parser.parse(JavaParseRequest("class GeneratedFailure {}", Path("GeneratedFailure.java")))
            result = parser.parse(JavaParseRequest("class GeneratedControl {}", Path("GeneratedControl.java")))
        self.assertEqual(result.parser_version, parser.parser_version)
        self.assertEqual([call.args[0] for call in run.call_args_list], [["--version"], [], []])

    def test_later_fatal_report_drains_earlier_source(self):
        from contextlib import nullcontext
        from threading import Event
        from types import SimpleNamespace
        from pi_platform.adapters.ingest.local_pipeline_driver import LocalPipelineDriver

        later = Event()
        def run(source, *_args, **_kwargs):
            if source.number == 0:
                self.assertTrue(later.wait(3))
                Event().wait(0.05)
            else:
                later.set()
            return SimpleNamespace(error_category='internal_error' if source.number else None,
                                   number=source.number)

        driver = SimpleNamespace(
            parse_workers=2, _parallel_safe=True, _cache=SimpleNamespace(source_buffer=True),
            memory_probe=lambda: 100, memory_target_percent=90, worker_peak_estimator=lambda _: 10,
            resource_pool=SimpleNamespace(capacity=2, acquire=lambda _: nullcontext()), run=run,
        )
        sources = [SimpleNamespace(family="java_source", number=i) for i in range(2)]
        reports = LocalPipelineDriver.run_many(driver, sources, None)
        self.assertEqual([report.number for report in reports], [0, 1])


if __name__ == '__main__':
    unittest.main()
