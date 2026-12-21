"""Serving controls must apply to the production monitor and source inventory."""

import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pi_platform.adapters.ui.composition import build_ui_service
from pi_platform.adapters.ui.http_server import UiHttpServer
from pi_platform.core.ingest.failures import RefreshInterrupted
from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery
from pi_platform.core.sync.version_monitor import PollingProjectVersionMonitor, read_project_version


class IndexingAdminTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / 'runtime'
        service, ready = build_ui_service(repo_root=self.root, cache_root=self.cache, defer_runtime=True)
        self.server = UiHttpServer(service, port=0, token='local-test-token', readiness=ready.is_ready)
        self.server.source_exclusion_cache = self.cache
        self.server.start_background()
        self.addCleanup(self.server.stop)

    def call(self, endpoint, data=None, *, auth=True):
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer local-test-token'
        req = Request(self.server.address + '/api/v1/admin/' + endpoint,
                      data=json.dumps(data).encode() if data is not None else None,
                      headers=headers, method='PUT' if data is not None else 'GET')
        with urlopen(req, timeout=5) as response:
            return json.load(response)

    def test_log_defaults_and_custom_masks_control_refresh_inputs(self):
        folder = self.root / 'docs'
        folder.mkdir()
        (folder / 'run.log').write_text('started', encoding='utf-8')
        (folder / '03.LOG').write_text('started', encoding='utf-8')
        (folder / 'run.log.1').write_text('previous', encoding='utf-8')
        (folder / 'draft.md').write_text('# draft', encoding='utf-8')
        (self.root / 'README.md').write_text('# project', encoding='utf-8')
        defaults = self.call('source-exclusions')['patterns']
        self.assertIn('*.log', defaults)
        self.assertIn('*.LOG', defaults)
        before = read_project_version(self.root, cache_root=self.cache)
        (folder / 'run.log').write_text('more logging', encoding='utf-8')
        self.assertEqual(read_project_version(self.root, cache_root=self.cache), before)
        with self.assertRaises(HTTPError) as forbidden:
            self.call('source-exclusions', {'patterns': []}, auth=False)
        self.assertEqual(forbidden.exception.code, 401)
        forbidden.exception.close()
        self.call('source-exclusions', {'patterns': [*defaults, 'docs/**']})
        self.assertEqual([entry.path for entry in RepositorySourceDiscovery.for_cache(self.cache)
                          .discover(self.root).entries], ['README.md'])
        self.assertNotEqual(read_project_version(self.root, cache_root=self.cache), before)
        (self.root / 'requested.log').write_text('explicitly included log', encoding='utf-8')
        self.call('source-exclusions', {'patterns': []})
        paths = {entry.path for entry in RepositorySourceDiscovery.for_cache(self.cache)
                 .discover(self.root).entries}
        self.assertIn('requested.log', paths)
        self.assertNotIn('runtime/config/source-exclusions.json', paths)

    def test_pause_interrupts_refresh_and_persists_until_unpaused(self):
        started = threading.Event()
        interrupted = threading.Event()

        def refresh(_event):
            started.set()
            if monitor.refresh_cancelled.wait(5):
                interrupted.set()
                raise RefreshInterrupted()

        monitor = PollingProjectVersionMonitor(self.root, on_change=refresh, cache_root=self.cache)
        self.server.indexing_control = monitor

        outcomes = []

        def poll():
            try:
                monitor.poll_once()
            except RefreshInterrupted:
                outcomes.append('interrupted')

        worker = threading.Thread(target=poll)
        worker.start()
        self.addCleanup(worker.join, 6)
        self.assertTrue(started.wait(5))
        self.assertTrue(self.call('indexing', {'paused': True})['paused'])
        worker.join(timeout=5)
        self.assertTrue(interrupted.is_set())
        self.assertEqual(outcomes, ["interrupted"])
        self.assertEqual(self.call('indexing'), {'paused': True, 'draining': False})
        calls = []
        restarted = PollingProjectVersionMonitor(self.root, on_change=calls.append, cache_root=self.cache)
        self.server.indexing_control = restarted
        self.assertIsNone(restarted.poll_once())
        self.assertEqual(calls, [])
        self.assertFalse(self.call('indexing', {'paused': False})['paused'])
        self.assertIsNotNone(restarted.poll_once())
        self.assertEqual(len(calls), 1)
