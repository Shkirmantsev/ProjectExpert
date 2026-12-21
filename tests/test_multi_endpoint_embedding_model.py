"""Deterministic scheduler evidence fixtures; these are not hardware benchmarks."""
from dataclasses import replace
import threading
import unittest
from unittest.mock import patch

from pi_platform.adapters.retrieval.multi_endpoint_embedding_model import (
    EmbeddingEndpoint, EndpointParityEvidence, MultiEndpointEvidence,
    MultiEndpointEmbeddingModel, benchmark_document_endpoints,
)
from pi_platform.adapters.retrieval.embedding_model_factory import EmbeddingModelFactory
from pi_platform.core.retrieval.semantic_index_service import CountingEmbeddingModel
from pi_platform.ports.retrieval.embedding_profile import EMBEDDINGGEMMA2_512, EMBEDDINGGEMMA2_GGUF_512
from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError, EmbeddingModelError, EmbeddingRequest, EmbeddingRole


class MultiEndpointTests(unittest.TestCase):
    def setUp(self):
        self.models=[CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_512) for _ in range(2)]
        self.endpoints=tuple(EmbeddingEndpoint(str(i),model,'runtime-'+str(i),'pinned-model',
            ('device-'+str(i),),lambda i=i:('runtime-'+str(i),'pinned-model')) for i,model in enumerate(self.models))
        # Fixture values test the gate only, not a speed claim.
        self.evidence=MultiEndpointEvidence(tuple(endpoint.signature() for endpoint in self.endpoints),
            EMBEDDINGGEMMA2_512.identity(),'representative-fixture', {'0':(10.,10.,10.),'1':(11.,11.,11.)},
            (15.,15.,15.), tuple(EndpointParityEvidence(str(i),1.,0.,(('a','b'),('b','a')),(('a','b'),('b','a')))
                                for i in range(2)),
            batch_size=1, combined_topk=(('a','b'),('b','a')))

    def build(self, **kwargs):
        kwargs.setdefault('batch_size',1)
        kwargs.setdefault('enabled',True)
        return MultiEndpointEmbeddingModel(self.endpoints,self.evidence,**kwargs)

    def test_mixed_window_uses_qualified_text_pool_in_original_order(self):
        from pi_platform.adapters.retrieval.managed_document_pool import ManagedDocumentPool
        from unittest.mock import Mock
        model = ManagedDocumentPool(self.models[0], self.endpoints)
        model.dispatcher = Mock(completed_text_inputs={'1': 2}, completed_workers=('1',), failed_workers=())
        model.attempted = True
        model.dispatcher.embed_requests.return_value = [[1], [3]]
        items = [EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT, image_path='a.png' if i == 2 else None)
                 for i in (1, 2, 3)]
        with patch.object(model.primary, "embed_requests", return_value=[[2]]) as primary:
            self.assertEqual(model.embed_requests(items), [[1], [2], [3]])
            self.assertEqual(model.status['completed_text_inputs'], {'1': 2})
            primary.assert_called_once_with([items[1]])
            model.dispatcher.embed_requests.assert_called_once_with([items[0], items[2]], cancellation=None)

    def test_permanent_failure_survives_dispatch_entry_without_workers(self):
        model = self.build()
        probe = lambda: False
        model._failed[1] = ('unavailable', True, None)
        error = EmbeddingEndpointError('auth', reason='auth', retryable=False, recovery_probe=probe)
        with patch.object(self.models[0], 'embed_requests', side_effect=error) as send:
            for _ in range(2):
                with self.assertRaises(EmbeddingEndpointError) as caught:
                    model.embed_requests([EmbeddingRequest('a', EmbeddingRole.DOCUMENT)])
                self.assertEqual(caught.exception.reason, 'auth')
                self.assertFalse(caught.exception.retryable)
                self.assertIs(caught.exception.recovery_probe, probe)
            self.assertEqual(send.call_count, 1)

    def test_opt_in_off_by_default_factory_uses_explicit_ports_only(self):
        with patch.dict('os.environ',{'PI_EMBED_MULTI_BACKEND':'0'}):
            with self.assertRaisesRegex(EmbeddingModelError,'disabled'):
                MultiEndpointEmbeddingModel(self.endpoints,self.evidence,batch_size=1)
        model=EmbeddingModelFactory().build_multi_endpoint(self.endpoints,self.evidence,batch_size=1,enabled=True)
        self.assertEqual(model.profile().identity(),EMBEDDINGGEMMA2_512.identity())

    def test_gates_profile_runtime_physical_devices_quality_and_actual_speedup(self):
        for evidence in (
            replace(self.evidence,parity=()),
            replace(self.evidence,parity=self.evidence.parity[1:]),
            replace(self.evidence,parity=(
                self.evidence.parity[0],
                replace(self.evidence.parity[1], baseline_topk=(('c',),('d',)), candidate_topk=(('c',),('d',))),
            )),
            replace(self.evidence,combined_topk=()),
            replace(self.evidence,parity=(replace(self.evidence.parity[0],minimum_cosine=0.9), self.evidence.parity[1])),
            replace(self.evidence,parity=(replace(self.evidence.parity[0],candidate_topk=(('b','a'),('b','a'))), self.evidence.parity[1])),
            replace(self.evidence,combined_per_second=(11.,11.,11.)),
            replace(self.evidence,standalone_per_second={'0':(10.,),'1':(11.,)*3}),
            replace(self.evidence,workload_identity=''),
            replace(self.evidence,stage='query_embedding'),
            replace(self.evidence,endpoint_signatures=()),
        ):
            with self.subTest(evidence=evidence):
                with self.assertRaises(EmbeddingModelError):
                    MultiEndpointEmbeddingModel(self.endpoints,evidence,batch_size=1,enabled=True)
        for endpoint in (
            replace(self.endpoints[1],physical_devices=('device-0',)),
            replace(self.endpoints[1],model_identity='other'),
            replace(self.endpoints[1],identity_probe=lambda:('different','pinned-model')),
            replace(self.endpoints[1],model=CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_GGUF_512)),
        ):
            with self.assertRaises(EmbeddingModelError):
                MultiEndpointEmbeddingModel((self.endpoints[0],endpoint),self.evidence,batch_size=1,enabled=True)

    def test_parallel_batches_preserve_order_with_one_inflight_call_per_endpoint(self):
        model=self.build()
        barrier=threading.Barrier(2)
        originals=[item.embed_requests for item in self.models]
        entered=[0,0]
        def first(index,requests):
            entered[index]+=1
            if entered[index] == 1:
                barrier.wait(timeout=2)
            return originals[index](requests)
        with patch.object(self.models[0],'embed_requests',side_effect=lambda requests:first(0,requests)), \
             patch.object(self.models[1],'embed_requests',side_effect=lambda requests:first(1,requests)):
            actual=model.embed_batch([str(i) for i in range(9)])
        self.assertEqual(actual,[self.models[0]._deterministic_vector(str(i)) for i in range(9)])
        self.assertTrue(all(entered))

    def test_semantic_index_feeds_more_than_one_endpoint_request(self):
        from tempfile import TemporaryDirectory
        from pi_platform.adapters.runtime.usearch_dense_index import USearchDenseIndex
        from pi_platform.core.retrieval.semantic_index_service import InMemoryVectorRecordStore, SemanticIndexService
        from tests.test_semantic_index_service import _make_chunk

        evidence = replace(self.evidence, batch_size=32)
        model = MultiEndpointEmbeddingModel(self.endpoints, evidence, enabled=True)
        chunks = [_make_chunk(str(i), f'text {i}') for i in range(96)]
        # Warm half of the last window so cache hits cannot consume endpoint work.
        with TemporaryDirectory() as root:
            store = InMemoryVectorRecordStore()
            dense = USearchDenseIndex(embedding_profile_hash=model.profile().identity(),
                                      cache_root=root, prefer_real=False)
            SemanticIndexService(embedding_model=self.models[0], vector_record_store=store,
                                 dense_index=dense).embed_active_chunks(chunks[:32])
            self.models[0].embed_request_calls.clear()
            report = SemanticIndexService(embedding_model=model, vector_record_store=store,
                                           dense_index=dense).embed_active_chunks(chunks)
        self.assertEqual((report.reused_count, report.embedded_count), (32, 64))
        self.assertEqual([len(port.embed_request_calls) for port in self.models], [32, 32])

    def test_image_document_stays_on_primary_while_text_can_use_secondary(self):
        model = self.build()
        requests = [EmbeddingRequest('text-a', EmbeddingRole.DOCUMENT),
                    EmbeddingRequest('figure', EmbeddingRole.DOCUMENT, image_path='fixture.png'),
                    EmbeddingRequest('text-b', EmbeddingRole.DOCUMENT)]
        vectors = model.embed_requests(requests)
        self.assertEqual(vectors, [self.models[0]._deterministic_vector(request.text) for request in requests])
        self.assertIn(requests[1], self.models[0].embed_request_calls)
        self.assertEqual(self.models[1].embed_request_calls, [requests[2]])

    def test_failed_endpoint_retries_only_its_missing_batch(self):
        model=self.build()
        original=self.models[0].embed_requests
        with patch.object(self.models[1],'embed_requests',side_effect=EmbeddingModelError('fixture down')):
            output=model.embed_batch(['a','b','c','d'])
        self.assertEqual(output,[self.models[0]._deterministic_vector(text) for text in ['a','b','c','d']])
        self.assertEqual(sorted(request.text for request in self.models[0].embed_request_calls),['a','b','c','d'])

    def test_refused_primary_text_is_retried_on_qualified_secondary(self):
        model = self.build()
        with patch.object(self.models[0], 'embed_requests', side_effect=EmbeddingEndpointError('connection refused')):
            output = model.embed_batch(['a', 'b', 'c'])
        self.assertEqual(output, [self.models[1]._deterministic_vector(text) for text in ['a', 'b', 'c']])
        self.assertEqual(model.failed_workers, ('0',))
        self.assertCountEqual([request.text for request in self.models[1].embed_request_calls], ['a', 'b', 'c'])

    def test_refused_primary_media_is_not_sent_to_text_only_secondary(self):
        model = self.build()
        request = EmbeddingRequest('figure', EmbeddingRole.DOCUMENT, image_path='fixture.png')
        with patch.object(self.models[0], 'embed_requests', side_effect=EmbeddingEndpointError('connection refused')):
            with self.assertRaises(EmbeddingEndpointError):
                model.embed_requests([request])
        self.assertEqual(self.models[1].embed_request_calls, [])

    def test_all_endpoint_failures_exhaust_budget_without_returning_partial_vectors(self):
        model=self.build()
        with patch.object(self.models[0],'embed_requests',side_effect=EmbeddingModelError('down')), \
             patch.object(self.models[1],'embed_requests',side_effect=EmbeddingModelError('down')):
            with self.assertRaises(EmbeddingModelError):
                model.embed_batch(['a','b'])

    def test_identity_change_after_embedding_is_not_mixed_into_result(self):
        calls=[0]
        def probe():
            calls[0]+=1
            return ('runtime-1' if calls[0] <= 2 else 'replaced','pinned-model')
        endpoint=replace(self.endpoints[1],identity_probe=probe)
        self.endpoints=(self.endpoints[0],endpoint)
        model=self.build()
        output=model.embed_batch(['a','b','c'])
        self.assertEqual(output,[self.models[0]._deterministic_vector(text) for text in ['a','b','c']])

    def test_query_requests_remain_on_baseline_without_using_document_throughput(self):
        model=self.build()
        with patch.object(self.models[1],'embed_requests',side_effect=AssertionError('query dispatch')):
            output=model.embed_requests([EmbeddingRequest('query',EmbeddingRole.QUERY)])
        self.assertEqual(len(output),1)

    def test_document_benchmark_uses_actual_caller_corpus_and_repeated_completed_work(self):
        docs=[EmbeddingRequest(text,EmbeddingRole.DOCUMENT) for text in ['a','b','c','d']]
        queries=[EmbeddingRequest(text,EmbeddingRole.QUERY) for text in ['a','c']]
        times=iter(range(18)) # Two times for each of nine real corpus runs.
        evidence=benchmark_document_endpoints(self.endpoints,docs,queries,batch_size=1,clock=lambda:next(times))
        self.assertEqual(len(evidence.combined_per_second),3)
        self.assertEqual(evidence.combined_per_second,(4.,4.,4.))
        self.assertTrue(evidence.parity[0].passes())
        self.assertEqual(len(evidence.workload_identity),64)
        with self.assertRaisesRegex(EmbeddingModelError,'fastest standalone'):
            MultiEndpointEmbeddingModel(self.endpoints,evidence,batch_size=1,enabled=True)
        bad=CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_512)
        for text in ['a','b','c','d']:
            bad._vectors[text]=[-value for value in bad._deterministic_vector(text)]
        endpoint=replace(self.endpoints[1],model=bad)
        with self.assertRaisesRegex(EmbeddingModelError,'parity failed'):
            benchmark_document_endpoints((self.endpoints[0],endpoint),docs,queries,batch_size=1)

    def test_rate_trials_repeat_the_corpus_to_reach_the_minimum_duration(self):
        docs = [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in ['a', 'b', 'c', 'd']]
        queries = [EmbeddingRequest(text, EmbeddingRole.QUERY) for text in ['a', 'c']]
        clock = iter(range(100))
        observed = benchmark_document_endpoints(self.endpoints, docs, queries, batch_size=1,
                                                clock=lambda: next(clock), min_trial_seconds=5)
        self.assertEqual(observed.standalone_per_second, {'0': (4.,)*3, '1': (4.,)*3})
        self.assertTrue(all(port.embed_request_calls.count(docs[0]) >= 15 for port in self.models))

    def test_stalled_clock_rejects_an_incomplete_benchmark_trial(self):
        docs = [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in ['a', 'b']]
        queries = [EmbeddingRequest(text, EmbeddingRole.QUERY) for text in ['a', 'b']]
        clock = iter((0., 1., 1.))
        with self.assertRaises(EmbeddingModelError):
            benchmark_document_endpoints(self.endpoints, docs, queries, batch_size=1,
                                         clock=lambda: next(clock), min_trial_seconds=5)

    def test_cancelled_calibration_does_not_start_the_next_batch(self):
        from concurrent.futures import CancelledError

        stopped = threading.Event()
        token = type('Token', (), {'is_cancelled': lambda self: stopped.is_set()})()
        real_embed = self.models[0].embed_requests

        def finish_first_batch(requests):
            vectors = real_embed(requests)
            stopped.set()
            return vectors

        docs = [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in ['a', 'b', 'c', 'd']]
        queries = [EmbeddingRequest(text, EmbeddingRole.QUERY) for text in ['a', 'c']]
        with patch.object(self.models[0], 'embed_requests', side_effect=finish_first_batch):
            with self.assertRaises(CancelledError):
                benchmark_document_endpoints(self.endpoints, docs, queries, batch_size=1, cancellation=token)
        self.assertEqual(len(self.models[0].embed_request_calls), 1)
        self.assertEqual(self.models[1].embed_request_calls, [])

    def test_auto_picks_the_faster_pair_when_three_reduce_throughput(self):
        third = CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_512)
        endpoints = self.endpoints + (EmbeddingEndpoint(
            '2', third, 'runtime-2', 'pinned-model', ('device-2',), lambda: ('runtime-2', 'pinned-model')),)
        docs = [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in ['a', 'b', 'c', 'd']]
        queries = [EmbeddingRequest(text, EmbeddingRole.QUERY) for text in ['a', 'c']]
        # Three standalone profiles, the triple, then each pair. The first
        # pair is faster than every standalone and the triple.
        elapsed = [10.]*9 + [12.]*3 + [5.]*3 + [7.]*3 + [8.]*3
        ticks = iter(value for duration in elapsed for value in (0., duration))
        report = {}
        names, evidence = benchmark_document_endpoints(
            endpoints, docs, queries, batch_size=1, clock=lambda: next(ticks),
            select_fastest=True, measurements=report,
        )
        self.assertEqual(names, ('0', '1'))
        self.assertEqual(evidence.combined_per_second, (.8,)*3)
        self.assertEqual(set(report['combined_per_second']), {'0+1+2', '0+1', '0+2', '1+2'})

    def test_adaptive_dispatch_gives_a_slower_worker_a_smaller_first_batch(self):
        evidence = replace(self.evidence, batch_size=4, adaptive_batches=True,
                           standalone_per_second={'0': (5.,)*3, '1': (10.,)*3})
        model = MultiEndpointEmbeddingModel(self.endpoints, evidence, batch_size=4, enabled=True)
        originals = [port.embed_requests for port in self.models]
        with patch.object(self.models[0], 'embed_requests', wraps=originals[0]) as slower, \
                patch.object(self.models[1], 'embed_requests', wraps=originals[1]) as faster:
            texts = list(map(str, range(8)))
            result = model.embed_batch(texts)
        self.assertEqual(len(slower.call_args_list[0].args[0]), 2)
        self.assertEqual(len(faster.call_args_list[0].args[0]), 4)
        self.assertEqual(result, [self.models[0]._deterministic_vector(text) for text in texts])

    def test_adaptive_dispatch_updates_batch_sizes_from_live_work(self):
        from pi_platform.adapters.retrieval.multi_endpoint_embedding_model import _vectors

        evidence = replace(self.evidence, batch_size=4, adaptive_batches=True,
                           standalone_per_second={'0': (5.,)*3, '1': (10.,)*3})
        model = MultiEndpointEmbeddingModel(self.endpoints, evidence, batch_size=4, enabled=True)
        sizes = {'0': [], '1': []}

        def timed(endpoint, requests, profile, cancellation=None):
            sizes[endpoint.name].append(len(requests))
            return _vectors(endpoint, requests, profile, cancellation), .01 if endpoint.name == '0' else 1.

        with patch('pi_platform.adapters.retrieval.multi_endpoint_embedding_model._timed_vectors',
                   side_effect=timed):
            model.embed_batch(['a', 'b', 'c', 'd', 'e', 'f'])
            model.embed_batch(['g', 'h', 'i', 'j', 'k'])
        self.assertLess(sizes['0'][0], sizes['1'][0])
        self.assertGreater(sizes['0'][-1], sizes['0'][0])
        self.assertEqual(sum(map(sum, sizes.values())), 11)
        self.assertEqual(model.completed_text_inputs, {k: sum(v) for k, v in sizes.items()})

    def test_worker_recovers_from_singleton_batches_after_contention_lifts(self):
        from pi_platform.adapters.retrieval.multi_endpoint_embedding_model import _vectors

        evidence = replace(self.evidence, batch_size=4, adaptive_batches=True,
                           standalone_per_second={'0': (.1,)*3, '1': (10.,)*3})
        model = MultiEndpointEmbeddingModel(self.endpoints, evidence, batch_size=4, enabled=True)
        slow_sizes = []

        def timed(endpoint, requests, profile, cancellation=None):
            if endpoint.name == '0':
                slow_sizes.append(len(requests))
            return _vectors(endpoint, requests, profile, cancellation), .002 if endpoint.name == '0' else .4

        with patch('pi_platform.adapters.retrieval.multi_endpoint_embedding_model._timed_vectors',
                   side_effect=timed):
            for _ in range(3):
                result = model.embed_batch(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'])
        self.assertEqual(len(result), 8)
        self.assertEqual(slow_sizes[0], 1)
        self.assertGreater(max(slow_sizes), 1)

    def test_cancelled_dispatch_does_not_schedule_a_second_wave(self):
        from concurrent.futures import CancelledError

        model = self.build()
        stopped = threading.Event()
        token = type('Token', (), {'is_cancelled': lambda self: stopped.is_set()})()
        original = self.models[0].embed_requests
        other = self.models[1].embed_requests

        def finish_first_batch(requests):
            result = original(requests)
            stopped.set()
            return result

        def after_cancellation(requests):
            self.assertTrue(stopped.wait(timeout=2))
            return other(requests)

        with patch.object(self.models[0], 'embed_requests', side_effect=finish_first_batch), \
             patch.object(self.models[1], 'embed_requests', side_effect=after_cancellation):
            with self.assertRaises(CancelledError):
                model.embed_requests([EmbeddingRequest(str(i), EmbeddingRole.DOCUMENT) for i in range(9)],
                                     cancellation=token)
        self.assertEqual(len(self.models[0].embed_request_calls), 1)
        self.assertLessEqual(len(self.models[1].embed_request_calls), 1)

    def test_adaptive_mix_of_mid_run_failures_and_retries_preserves_each_position(self):
        import random

        from pi_platform.adapters.retrieval.multi_endpoint_embedding_model import _vectors

        random_source = random.Random(127)
        primary = CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_512)
        emergency = EmbeddingEndpoint('cpu', primary, 'cpu-runtime', 'pinned-model',
                                      ('cpu',), lambda: ('cpu-runtime', 'pinned-model'))
        for _ in range(32):
            for port in (*self.models, primary):
                port.embed_request_calls.clear()
            limits = [random_source.randrange(4), random_source.randrange(4)]
            batch_size = random_source.randrange(1, 7)
            evidence = replace(self.evidence, batch_size=batch_size, adaptive_batches=True,
                               standalone_per_second={'0': (random_source.uniform(1, 10),)*3, '1': (11.,)*3})
            model = MultiEndpointEmbeddingModel(self.endpoints, evidence, batch_size=batch_size,
                                                enabled=True, emergency=emergency)
            completed = {'0': 0, '1': 0}

            def timed(endpoint, requests, profile, cancellation=None):
                name = endpoint.name
                if completed[name] >= limits[int(name)]:
                    raise EmbeddingModelError('fixture worker stopped')
                completed[name] += 1
                return _vectors(endpoint, requests, profile, cancellation), len(requests) / (5 + int(name))

            texts = [str(i) for i in range(random_source.randrange(10, 30))]
            with patch('pi_platform.adapters.retrieval.multi_endpoint_embedding_model._timed_vectors',
                       side_effect=timed):
                result = model.embed_batch(texts)
            self.assertEqual(result, [primary._deterministic_vector(text) for text in texts])
            embedded = [request.text for port in (*self.models, primary) for request in port.embed_request_calls]
            self.assertCountEqual(embedded, texts)

    def test_two_failed_document_workers_only_retry_unfinished_text_on_primary(self):
        primary = CountingEmbeddingModel(profile=EMBEDDINGGEMMA2_512)
        emergency = EmbeddingEndpoint('cpu', primary, 'cpu-runtime', 'pinned-model',
                                      ('cpu',), lambda: ('cpu-runtime', 'pinned-model'))
        model = MultiEndpointEmbeddingModel(self.endpoints, self.evidence, batch_size=1,
                                            enabled=True, emergency=emergency)
        with patch.object(self.models[1], 'embed_requests', side_effect=EmbeddingModelError('offline')):
            result = model.embed_batch(['old', 'new'])
            self.assertEqual(len(result), 2)
        with patch.object(self.models[0], 'embed_requests', side_effect=EmbeddingModelError('offline')):
            result = model.embed_batch(['next'])
        self.assertEqual(result, [primary._deterministic_vector('next')])
        self.assertEqual(model.completed_workers, ('cpu',))
