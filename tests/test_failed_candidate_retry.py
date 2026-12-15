import tempfile
import unittest
from pathlib import Path
from pi_platform.core.sync.version_monitor import PollingProjectVersionMonitor, ProjectVersionState


class FailedCandidateTests(unittest.TestCase):
    def test_interrupt_never_consumes_retry_budget(self):
        from pi_platform.core.ingest.failures import RefreshInterrupted
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as raw:
            refresh = Mock(side_effect=[RefreshInterrupted() for _ in range(5)] + [None])
            monitor = PollingProjectVersionMonitor(Path(raw), on_change=refresh,
                state_reader=lambda: ProjectVersionState('h', 'b', 'f'))
            for _ in range(5):
                with self.assertRaises(RefreshInterrupted):
                    monitor.poll_once()
                self.assertFalse(monitor._failure_path.exists())
            self.assertIsNotNone(monitor.poll_once())

    def test_restore_interrupt_upgrades_existing_job(self):
        from pi_platform.adapters.ui.retrieval_admin_routes import RetrievalAdminRoutes
        from unittest.mock import Mock
        routes = RetrievalAdminRoutes()
        routes._persist_job = Mock()
        routes.interrupt_refresh = Mock()
        job = routes.enqueue_job('knowledge.restore')
        self.assertEqual(job, routes.enqueue_job('knowledge.restore', interrupt=False))
        routes._jobs[job]['status'] = 'running'
        self.assertEqual(job, routes.enqueue_job('knowledge.restore', interrupt=True))
        routes.interrupt_refresh.assert_called_once_with()
        self.assertEqual(len(routes._jobs), 1)

    def test_permanent_candidate_survives_restart_manual_retry_and_changed_input(self):
        from pi_platform.core.ingest.failures import CandidateIndexingError
        with tempfile.TemporaryDirectory() as raw:
            state = [ProjectVersionState('head', 'main', 'one')]
            calls = []
            def fail(event):
                calls.append(event)
                raise CandidateIndexingError({'permanent': 2})
            def monitor():
                return PollingProjectVersionMonitor(Path(raw), on_change=fail, state_reader=lambda: state[0])
            m = monitor()
            with self.assertRaises(CandidateIndexingError): m.poll_once()
            for _ in range(4): self.assertIsNone(m.poll_once())
            m = monitor(); self.assertIsNone(m.poll_once())
            m.request_refresh()
            with self.assertRaises(CandidateIndexingError): m.poll_once()
            self.assertEqual(len(calls), 2)
            state[0] = ProjectVersionState('head', 'main', 'two')
            with self.assertRaises(CandidateIndexingError): m.poll_once()
            self.assertEqual(len(calls), 3)

    def test_transient_candidate_recovers_after_backoff_without_an_edit(self):
        from unittest.mock import patch
        from pi_platform.core.ingest.failures import CandidateIndexingError
        with tempfile.TemporaryDirectory() as raw:
            calls = []
            def refresh(event):
                calls.append(event)
                if len(calls) == 1: raise CandidateIndexingError({'transient': 1})
            m = PollingProjectVersionMonitor(Path(raw), on_change=refresh,
                state_reader=lambda: ProjectVersionState('h', 'b', 'f'))
            with patch('pi_platform.core.sync.version_monitor.time.time', return_value=100):
                with self.assertRaises(CandidateIndexingError): m.poll_once()
                self.assertIsNone(m.poll_once())
            with patch('pi_platform.core.sync.version_monitor.time.time', return_value=111):
                self.assertIsNotNone(m.poll_once())
            self.assertEqual(len(calls), 2)

    def test_first_start_failure_binds_effective_settings_without_repeating(self):
        from pi_platform.cli.main import _bootstrap_and_index_target
        from pi_platform.core.ingest.failures import CandidateIndexingError
        from tests.test_portable_canonical_sync import PortableProductionTests
        fixture = PortableProductionTests('test_cold_clone_skips_parser_and_document_embedding_and_queries')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        (fixture.root / 'legacy.sql').write_bytes(b'invalid\x00source')
        calls = []
        def refresh(event):
            calls.append(event)
            return _bootstrap_and_index_target(fixture.root)
        m = PollingProjectVersionMonitor(fixture.root, on_change=refresh)
        with self.assertRaises(CandidateIndexingError): m.poll_once()
        for _ in range(3): self.assertIsNone(m.poll_once())
        self.assertEqual(len(calls), 1)

    def test_changed_runtime_asset_identity_unblocks_same_source_bytes(self):
        import os
        from unittest.mock import patch
        from pi_platform.core.ingest.failures import CandidateIndexingError
        with tempfile.TemporaryDirectory() as raw:
            calls = []
            def refresh(event):
                calls.append(event)
                raise CandidateIndexingError({'configuration_error': 1})
            m = PollingProjectVersionMonitor(Path(raw), on_change=refresh)
            with patch.dict(os.environ, {'PI_ASSET_MANIFEST_SHA256': '1'*64}):
                with self.assertRaises(CandidateIndexingError): m.poll_once()
                self.assertIsNone(m.poll_once())
            with patch.dict(os.environ, {'PI_ASSET_MANIFEST_SHA256': '2'*64}):
                with self.assertRaises(CandidateIndexingError): m.poll_once()
            self.assertEqual(len(calls), 2)

    def test_dependency_exhausts_retry_without_counting_failed_sources(self):
        import json
        from unittest.mock import patch
        from pi_platform.core.ingest.failures import EmbeddingDependencyFailure
        from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError
        with tempfile.TemporaryDirectory() as raw:
            def refresh(event):
                raise EmbeddingDependencyFailure(EmbeddingEndpointError("private URL"), operation="index-embedding")

            monitor = PollingProjectVersionMonitor(Path(raw), on_change=refresh,
                state_reader=lambda: ProjectVersionState("h", "b", "f"))
            for attempt in range(5):
                with patch("pi_platform.core.sync.version_monitor.time.time", return_value=1000 * attempt):
                    with self.assertRaisesRegex(EmbeddingDependencyFailure, "Embedding endpoint failure"):
                        monitor.poll_once()
            record = json.loads(monitor._failure_path.read_text())
            self.assertEqual(record["state"], "blocked-by-embedding-endpoint")
            self.assertEqual(record["categories"], {})
            self.assertEqual(record["operation"], "index-embedding")
            self.assertNotIn("private URL", str(record))
            self.assertIsNone(monitor.poll_once())

            restarted = PollingProjectVersionMonitor(Path(raw), on_change=lambda _: None,
                state_reader=lambda: ProjectVersionState("h", "b", "f"))
            self.assertIsNotNone(restarted.poll_once())
            self.assertFalse(restarted._failure_path.exists())

    def test_suspended_dependency_probes_at_most_once_a_minute_and_resumes(self):
        from unittest.mock import patch, Mock
        from pi_platform.core.ingest.failures import EmbeddingDependencyFailure
        from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError
        with tempfile.TemporaryDirectory() as raw:
            probe = Mock(side_effect=[False, True])
            failed = EmbeddingDependencyFailure(EmbeddingEndpointError("offline", recovery_probe=probe),
                                                operation="index-embedding")
            refresh = Mock(side_effect=[failed] * 5 + [None])
            monitor = PollingProjectVersionMonitor(Path(raw), on_change=refresh,
                state_reader=lambda: ProjectVersionState("h", "b", "f"))
            module = "pi_platform.core.sync.version_monitor.time"
            with patch(f"{module}.monotonic", return_value=0):
                for attempt in range(5):
                    with patch(f"{module}.time", return_value=1000 * attempt):
                        with self.assertRaises(EmbeddingDependencyFailure):
                            monitor.poll_once()
            for now in [59, 60, 61, 119]:
                with patch(f"{module}.monotonic", return_value=now):
                    self.assertIsNone(monitor.poll_once())
            with patch(f"{module}.monotonic", return_value=120):
                self.assertIsNotNone(monitor.poll_once())
                self.assertIsNone(monitor.poll_once())
            self.assertEqual(refresh.call_count, 6)
            self.assertEqual(probe.call_count, 2)

    def test_confirmed_restore_signals_refresh_and_waits_for_release(self):
        import threading
        with tempfile.TemporaryDirectory() as raw:
            started = threading.Event()
            yielded = threading.Event()
            order = []

            def refresh(event):
                started.set()
                if monitor.refresh_cancelled.wait(2):
                    order.append("yield")
                    yielded.set()

            monitor = PollingProjectVersionMonitor(Path(raw), on_change=refresh,
                state_reader=lambda: ProjectVersionState("h", "b", "f"))
            builder = threading.Thread(target=monitor.poll_once)
            builder.start()
            self.addCleanup(builder.join, 3)
            self.assertTrue(started.wait(2))

            def restore():
                order.append("restore")
                return "restored", None

            self.assertEqual(monitor.restore(restore, interrupt=True), "restored")
            self.assertTrue(yielded.is_set())
            self.assertEqual(order, ["yield", "restore"])
