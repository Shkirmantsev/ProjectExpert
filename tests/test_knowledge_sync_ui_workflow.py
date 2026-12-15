"""Administrator workflow, real proposal review, and private preferences."""
import json
import os
import time
import unittest
from unittest.mock import patch

from tests.test_portable_canonical_sync import PortableProductionTests, git
from pi_platform.adapters.orchestration.knowledge_sync import KnowledgeSyncCoordinator
from pi_platform.adapters.ui.retrieval_admin_routes import RetrievalAdminRoutes, create_dispatcher


class KnowledgeWorkflowTests(PortableProductionTests):
    def test_reindex_job_history_survives_route_recreation(self):
        routes = RetrievalAdminRoutes(target_repo=self.root)
        routes.knowledge_sync = self.coordinator()
        def reindex(kind, details):
            runtime = self.build()
            self.publish_runtime(runtime)
            return {'source_parse_misses': runtime.extra['source_parse_misses'],
                    'new_vectors': runtime.extra['indexing_report'].embedded_count}
        routes.job_executor = reindex
        job = routes.handle_reindex().body['job_id']
        completed = self.wait_job(routes, job)
        restored = RetrievalAdminRoutes(target_repo=self.root)
        restored.knowledge_sync = self.coordinator()
        self.assertEqual(restored.job_view(job), completed)
    def test_http_restore_publishes_query_ready_without_parsing_or_embedding(self):
        import urllib.request
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.adapters.ui.http_server import UiHttpServer
        from pi_platform.cli.main import _bootstrap_and_index_target, _restore_served_target
        from pi_platform.core.sync.version_monitor import PollingProjectVersionMonitor
        self.publish_runtime(self.build())
        self.publish(self.stage(vectors=True))
        clone = self.clone()
        service, ready = build_ui_service(repo_root=clone, defer_runtime=True)
        server = UiHttpServer(service, readiness=ready.is_ready, token='fixture-token')
        coordinator = KnowledgeSyncCoordinator(clone, self.cache(clone), authenticated_operator=True,
            index=lambda **kw: _bootstrap_and_index_target(clone, service=service, readiness=ready,
                                                          cache_root=self.cache(clone), **kw))
        server.admin_routes.knowledge_sync = coordinator
        def unexpected_delta(_event):
            self.fail('Strict restore must leave the polling baseline current without a delta')
        monitor = PollingProjectVersionMonitor(clone, on_change=unexpected_delta, cache_root=self.cache(clone))
        server.admin_routes.job_executor = lambda kind, details: _restore_served_target(
            coordinator, monitor, service._retrieval)
        server.start_background()
        self.addCleanup(server.stop)
        def request(path, body=None):
            req = urllib.request.Request(server.address + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={'Authorization': 'Bearer fixture-token', 'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)
        with patch('pi_platform.adapters.ingest.local_pipeline_driver.LocalPipelineDriver.run_many',
                   side_effect=AssertionError('HTTP restore scheduled parsing')), patch(
                   'pi_platform.adapters.retrieval.hashing_embedding_model.HashingEmbeddingAdapter.embed_request',
                   side_effect=AssertionError('HTTP restore called model')), patch(
                   'pi_platform.adapters.orchestration.managed_runtime.apply_selection',
                   side_effect=AssertionError('HTTP restore calibrated the embedding runtime')):
            job = request('/api/v1/admin/knowledge/restore', {})['job_id']
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                result = request('/api/v1/admin/jobs/' + job)
                if result['status'] in {'failed', 'completed'}:
                    break
                time.sleep(0.01)
            self.assertEqual(result['status'], 'completed', result)
            self.assertTrue(result['result']['searchReady'], result)
            self.assertIsNone(monitor.poll_once())
            (clone / 'pending.md').write_text('# A source still needs indexing', encoding='utf-8')
            incomplete = _restore_served_target(coordinator, monitor, service._retrieval)
            self.assertTrue(incomplete['requiresReindex'], incomplete)
            self.assertTrue(incomplete['searchReady'], incomplete)
            self.assertTrue(ready.is_ready())
        self.assertTrue(ready.is_ready())
        self.assertEqual(request('/api/v1/admin/knowledge/status')['localIndexReady'], False)
    def test_project_preference_controls_auto_export_after_local_publication(self):
        from pi_platform.cli.main import _bootstrap_and_index_target
        coordinator = self.coordinator()
        coordinator.save_settings({'share_enabled': True, 'include_vectors': True})
        with patch.dict(os.environ, {'PI_PORTABLE_EXPORT': 'off', 'PI_OPERATOR_APPROVAL_KEY': '', 'PI_OPERATOR_APPROVAL_KEY_FILE': ''}):
            first = _bootstrap_and_index_target(self.root)
            self.assertTrue(first['ready'])
            self.assertFalse((self.root / 'project-knowledge').exists())
            coordinator.save_settings({'post_reindex_export': True})
            second = _bootstrap_and_index_target(self.root)
            self.assertTrue(second['ready'])
            self.assertEqual(second['portable_export']['state'], 'published')
            self.assertEqual(second['source_parse_misses'], 0)
            self.assertEqual(second['new_vectors'], 0)
            (self.cache() / 'security-state' / 'auto-export-grant').write_text('forged')
            failed = _bootstrap_and_index_target(self.root)
            self.assertTrue(failed['ready'])
            self.assertEqual(failed['portable_export']['state'], 'failed')

    def test_secret_file_loading_and_private_cache_ignore_work_in_git_worktrees(self):
        from pi_platform.core.sync.trusted_approval import HmacTrustedApprovalBoundary
        from pi_platform.ports import ApprovalRequest, ApprovalRejected
        path = self.base / 'operator.key'
        path.write_bytes(b'private-test-key-file-material\n')
        path.chmod(0o600)
        with patch.dict(os.environ, {'PI_OPERATOR_APPROVAL_KEY_FILE': str(path), 'PI_OPERATOR_APPROVAL_KEY': ''}):
            boundary = HmacTrustedApprovalBoundary()
            request = ApprovalRequest(action='materialise', repo_root=str(self.root))
            boundary.verify(request, boundary.issue(request))
            if os.name != 'nt':
                path.chmod(0o644)
                with self.assertRaises(ApprovalRejected):
                    HmacTrustedApprovalBoundary()
        worktree = self.base / 'worktree'
        git(self.root, 'worktree', 'add', '-b', 'review', str(worktree))
        from pi_platform.adapters.fs.private_cache import ensure_private_cache
        ensure_private_cache(worktree, self.cache(worktree))
        self.assertEqual(git(worktree, 'check-ignore', '.project-intelligence-cache/private.sqlite'),
                         '.project-intelligence-cache/private.sqlite')
    def coordinator(self, authenticated=True):
        return KnowledgeSyncCoordinator(self.root, self.cache(), authenticated_operator=authenticated)

    def test_admin_exports_reviews_and_publishes_without_browser_signing_secret(self):
        first = self.build()
        self.publish_runtime(first)
        coordinator = self.coordinator()
        routes = RetrievalAdminRoutes(target_repo=self.root)
        routes.knowledge_sync = coordinator
        def execute(kind, details):
            if kind == 'knowledge.export':
                return coordinator.proposal(coordinator.export()['stagingId'])
            return coordinator.publish(details['stagingId'], snapshot_id=details['snapshotId'])
        routes.job_executor = execute
        dispatch = create_dispatcher(routes)
        prefix = '/api/v1/admin/knowledge/'
        self.assertEqual(dispatch('PUT', prefix + 'settings', {'share_enabled': True}).status, 200)
        job = dispatch('POST', prefix + 'export', {}).body['job_id']
        result = self.wait_job(routes, job)['result']
        self.assertIn('changedPaths', result)
        self.assertNotIn('version', result)
        self.assertNotIn('key', json.dumps(result))
        self.assertFalse((self.root / 'project-knowledge').exists())
        request = {k: result[k] for k in ('stagingId', 'snapshotId')}
        self.assertEqual(dispatch('POST', prefix + 'publish', {**request, 'snapshotId': 'wrong'}).status, 400)
        job = dispatch('POST', prefix + 'publish', request).body['job_id']
        self.assertEqual(self.wait_job(routes, job)['result']['state'], 'published')
        fresh_routes = RetrievalAdminRoutes(target_repo=self.root)
        fresh_routes.knowledge_sync = self.coordinator()
        self.assertEqual(fresh_routes.job_view(job)['result']['state'], 'published')
        self.assertTrue(git(self.root, 'status', '--porcelain', '--', 'project-knowledge'))
        self.assertEqual(git(self.root, 'diff', '--cached', '--name-only'), '')
        key = self.cache() / 'security-state' / 'operator-approval.key'
        self.assertTrue(key.exists())
        if os.name != 'nt':
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.coordinator().settings()['share_enabled'], True)

    def test_submit_does_not_scan_shards_and_worker_verifies_once(self):
        from pi_platform.adapters.sync.portable_snapshot_reader import read_snapshot

        self.publish_runtime(self.build())
        coordinator = self.coordinator()
        coordinator.save_settings({'share_enabled': True})
        staged = coordinator.export()
        request = {key: staged[key] for key in ('stagingId', 'snapshotId')}
        routes = RetrievalAdminRoutes(target_repo=self.root)
        routes.knowledge_sync = coordinator
        path = '/api/v1/admin/knowledge/publish'
        with patch('pi_platform.adapters.sync.portable_snapshot_reader.read_snapshot',
                   wraps=read_snapshot) as scans:
            submission = routes.handle_knowledge('POST', path, request)
            self.assertEqual(submission.status, 202)
            self.assertEqual(scans.call_count, 0)
            details = routes._jobs[submission.body['job_id']]['details']
            coordinator.publish(details['stagingId'], snapshot_id=details['snapshotId'])
            self.assertEqual(scans.call_count, 1)
        self.assertTrue((self.root / 'project-knowledge/manifests/portable-v2.json').is_file())

    def test_worker_rejects_proposal_identity_changed_since_submission(self):
        from pi_platform.adapters.sync.portable_format import decode, encode

        self.publish_runtime(self.build())
        coordinator = self.coordinator()
        coordinator.save_settings({'share_enabled': True})
        staged = coordinator.export()
        request = {key: staged[key] for key in ('stagingId', 'snapshotId')}
        routes = RetrievalAdminRoutes(target_repo=self.root)
        routes.knowledge_sync = coordinator
        submission = routes.handle_knowledge('POST', '/api/v1/admin/knowledge/publish', request)
        self.assertEqual(submission.status, 202)
        metadata = self.cache() / 'portable-staging' / staged['stagingId'] / 'proposal.json'
        metadata.write_bytes(encode({**decode(metadata.read_bytes()), 'snapshotId': 'a' * 64}))
        with self.assertRaisesRegex(ValueError, 'Review the current proposal'):
            coordinator.publish(request['stagingId'], snapshot_id=request['snapshotId'])
        self.assertFalse((self.root / 'project-knowledge/manifests/portable-v2.json').exists())

    def test_publication_grant_remains_valid_for_a_750_second_write(self):
        from pi_platform.adapters.sync.portable_snapshot_exporter import _verify_installed_files
        from pi_platform.core.sync.trusted_approval import HmacTrustedApprovalBoundary

        self.publish_runtime(self.build())
        coordinator = self.coordinator()
        coordinator.save_settings({'share_enabled': True})
        staged = coordinator.export()
        now = 1000
        boundary = HmacTrustedApprovalBoundary(key=b'private-fixture-key', clock=lambda: now)

        def verify_and_advance(*args):
            nonlocal now
            _verify_installed_files(*args)
            now += 750

        with patch.dict(os.environ, {'PI_OPERATOR_APPROVAL_TTL_SECONDS': '86400'}), patch.object(
                coordinator, '_operator_boundary', return_value=boundary), patch(
                'pi_platform.adapters.sync.portable_snapshot_exporter._verify_installed_files',
                side_effect=verify_and_advance):
            self.assertEqual(coordinator.publish(staged['stagingId'])['state'], 'published')

    def wait_job(self, routes, job):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = routes.job_view(job)
            if view['status'] in {'completed', 'failed'}:
                self.assertEqual(view['status'], 'completed', view)
                return view
            time.sleep(0.01)
        self.fail('Knowledge job did not finish')

    def test_anonymous_operator_cannot_issue_publication_or_auto_grant(self):
        coordinator = self.coordinator(False)
        coordinator.save_settings({'share_enabled': True})
        with self.assertRaisesRegex(ValueError, 'Authenticated'):
            coordinator.save_settings({'post_reindex_export': True})
        self.assertFalse(coordinator.settings()['post_reindex_export'])
        self.publish_runtime(self.build())
        proposal = coordinator.export()
        with self.assertRaisesRegex(ValueError, 'Authenticated'):
            coordinator.publish(proposal['stagingId'])
        self.assertFalse((self.root / 'project-knowledge').exists())
        routes = RetrievalAdminRoutes(target_repo=self.root, caller_capability_provider=lambda: 'coding-agent')
        routes.knowledge_sync = coordinator
        for method, operation in [('GET', 'settings'), ('POST', 'restore'), ('POST', 'export'), ('POST', 'publish')]:
            self.assertEqual(create_dispatcher(routes)(method, '/api/v1/admin/knowledge/' + operation, {}).status, 403)

    def test_settings_reject_secrets_and_default_auto_export_is_off(self):
        coordinator = self.coordinator()
        self.assertEqual(coordinator.settings(), {'share_enabled': False, 'post_reindex_export': False, 'include_vectors': False})
        for value in ({'share_enabled': 'yes'}, {'key': 'private-key'}, {'post_reindex_export': True}):
            with self.assertRaises(ValueError):
                coordinator.save_settings(value)

    def test_complete_portable_import_uses_one_index_build_with_managed_runtime(self):
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import _refresh_served_target
        self.publish_runtime(self.build())
        self.publish(self.stage(vectors=True))
        clone = self.clone()
        service, ready = build_ui_service(repo_root=clone, cache_root=self.cache(clone), defer_runtime=True)
        with patch.dict(os.environ, {'PI_RUNTIME_CONTROL_URL': 'http://controller.invalid'}), patch(
                'pi_platform.adapters.orchestration.managed_runtime.apply_selection', return_value=None), patch(
                'pi_platform.adapters.ingest.local_pipeline_driver.LocalPipelineDriver.run_many',
                side_effect=AssertionError('complete import must not run a delta build')):
            summary = _refresh_served_target(clone, service=service, readiness=ready, cache_root=self.cache(clone))
        self.assertTrue(summary['ready'])
        self.assertEqual(summary['source_parse_misses'], 0)
        self.assertEqual(summary['new_vectors'], 0)
        self.assertGreater(summary['portable_import']['importedVectors'], 0)

    def test_partial_git_import_is_searchable_with_no_document_inference(self):
        import asyncio
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import (
            _bootstrap_and_index_target, _build_embedded_mcp_and_a2a, _refresh_served_target,
        )
        from pi_platform.adapters.sync.portable_format import PortableSnapshotError
        self.publish_runtime(self.build())
        self.publish(self.stage(vectors=False))
        clone = self.clone()
        (clone / 'pending.md').write_text('# Pending\n\nDelta chapter awaiting processing.\n', encoding='utf-8')
        service, ready = build_ui_service(repo_root=clone, cache_root=self.cache(clone), defer_runtime=True)
        server, _, _, _ = _build_embedded_mcp_and_a2a(
            target=clone, cache_root=self.cache(clone), service=service, readiness=ready)
        fixture = self

        def build(*args, **kwargs):
            if kwargs.get('restore_only'):
                with patch('pi_platform.adapters.ingest.local_pipeline_driver.LocalPipelineDriver.run_many',
                           side_effect=AssertionError('import parsed a source')), patch(
                           'pi_platform.adapters.retrieval.hashing_embedding_model.HashingEmbeddingAdapter.embed_request',
                           side_effect=AssertionError('import requested inference')):
                    return _bootstrap_and_index_target(*args, **kwargs)
            with patch.dict(os.environ, {'PI_INDEX_REQUIRE_COMPLETE': '0'}):
                with fixture.assertRaisesRegex(PortableSnapshotError, 'Finish the local index update'):
                    fixture.materialise.stage_active_index(clone, cache_root=fixture.cache(clone))
            with patch('pi_platform.adapters.retrieval.hashing_embedding_model.HashingEmbeddingAdapter.embed_request',
                       side_effect=AssertionError('text-only search requested inference')):
                response = asyncio.run(server.call_tool('project.search', {'text': 'refund customer payments'}))
            fixture.assertTrue(response['ok'], response)
            fixture.assertTrue(response['result']['hits'], response)
            fixture.assertTrue(response['result']['serving_version']['partial'])
            fixture.assertFalse(ready.is_ready(), 'a partial import must not indicate full index readiness')
            return _bootstrap_and_index_target(*args, **kwargs)

        with patch('pi_platform.cli.main._bootstrap_and_index_target', side_effect=build):
            summary = _refresh_served_target(clone, service=service, readiness=ready, cache_root=self.cache(clone))
        self.assertTrue(summary['ready'])
        self.assertEqual(summary['source_parse_misses'], 1)
        result = asyncio.run(server.call_tool('project.search', {'text': 'delta chapter'}))['result']
        self.assertNotIn('partial', result['serving_version'])
        self.assertTrue(any(hit['metadata']['sourcePath'] == 'pending.md' for hit in result['hits']))

    def test_published_mcp_tools_trace_graph_and_report_evidence_during_refresh(self):
        import asyncio
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import _bootstrap_and_index_target, _build_embedded_mcp_and_a2a
        from pi_platform.adapters.runtime.sharded_graph import LocalShardedGraph
        from pi_platform.core.canonical.value_types import Entity, KnowledgeState, Metadata, Relation

        target = self.root
        (target / 'billing.py').write_text('# REQ-42\ndef refund_payment():\n    return True\n', encoding='utf-8')
        architecture = target / 'docs/ARCHITECTURE.md'
        architecture.parent.mkdir()
        architecture.write_text('# Project architecture\n\nThe refund service checks transaction history.\n', encoding='utf-8')
        spec = target / 'openspec/specs/2026-12-08-refund-policy/spec.md'
        spec.parent.mkdir(parents=True)
        spec.write_text('# Requirement REQ-42\n\nRefunds need an original transaction.\n', encoding='utf-8')
        graph = LocalShardedGraph(target / 'project-knowledge/graph')
        graph.upsert_entity(Entity('REQ-42', 'requirement', 'Refund payment'))
        graph.upsert_entity(Entity('refund_payment', 'function', 'refund_payment',
                                   metadata=Metadata('repo:billing.py', '1', 'und', sourcePath='billing.py')))
        graph.upsert_entity(Entity('legacy-rule', 'requirement', 'Legacy rule', knowledgeState=KnowledgeState.STALE))
        graph.upsert_relation(Relation('refund_payment', 'REQ-42', 'IMPLEMENTS'))
        graph.upsert_relation(Relation('REQ-42', 'legacy-rule', 'CONTRADICTS'))
        service, ready = build_ui_service(repo_root=target, cache_root=self.cache(), defer_runtime=True)
        _bootstrap_and_index_target(target, service=service, readiness=ready, cache_root=self.cache())
        server, _, _, _ = _build_embedded_mcp_and_a2a(target=target, cache_root=self.cache(), service=service, readiness=ready)
        ready.begin_refresh()

        def call(name, **args):
            result = asyncio.run(server.call_tool('project.' + name, args))
            self.assertTrue(result['ok'], result)
            self.assertTrue(result['serving_version']['stale'])
            return result

        from pi_platform.ports.ui.rest_api import QueryRequest, UiActor
        browser_search = service.query(UiActor(actor_type='human', actor_id='test', role='viewer'),
                                       QueryRequest(text='refund customer payments'))
        self.assertTrue(browser_search.results)
        self.assertTrue(browser_search.serving_version['stale'])

        trace = call('trace_requirement', requirement_id='REQ-42')['trace']
        self.assertIn('IMPLEMENTS', {edge['relation']['family'] for edge in trace if 'relation' in edge})
        self.assertEqual(call('find_implementation', requirement_id='REQ-42')['implementations'][0]['entity']['id'],
                         'refund_payment')
        self.assertEqual(call('find_implementation', symbol='refund_payment')['implementations'][0]['citation']['path'],
                         'billing.py')
        self.assertEqual(call('find_references', symbol='refund_payment')['references'][0]['citation']['path'],
                         'billing.py')
        self.assertTrue(call('get_conflicts')['conflicts'])
        self.assertEqual(call('get_spec', spec_id='refund-policy')['matches'][0]['citation']['path'],
                         'openspec/specs/2026-12-08-refund-policy/spec.md')
        self.assertEqual(call('get_architecture')['architecture'][0]['citation']['path'], 'docs/ARCHITECTURE.md')
        self.assertIn('legacy-rule', call('get_stale_knowledge')['stale_fact_ids'])
        (target / 'billing.py').write_text('# REQ-42\ndef changed(): pass\n', encoding='utf-8')
        ready.end_refresh()
        git(target, 'checkout', '-b', 'different')
        result = asyncio.run(server.call_tool('project.trace_requirement', {'requirement_id': 'REQ-42'}))
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['type'], 'RuntimeNotReadyError')

    def test_live_mcp_wiki_write_is_published_by_incremental_monitor(self):
        import asyncio
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import _bootstrap_and_index_target, _build_embedded_mcp_and_a2a
        from pi_platform.core.sync.version_monitor import PollingProjectVersionMonitor
        target = self.root
        service, ready = build_ui_service(repo_root=target, cache_root=self.cache(), defer_runtime=True)
        summaries = []
        def refresh(_event):
            summaries.append(_bootstrap_and_index_target(target, service=service, readiness=ready, cache_root=self.cache()))
        monitor = PollingProjectVersionMonitor(target, on_change=refresh, cache_root=self.cache(), debounce_seconds=60)
        monitor.poll_once()
        server, _, _, _ = _build_embedded_mcp_and_a2a(target=target, cache_root=self.cache(), service=service,
                                                      readiness=ready, refresh_requested=monitor.request_refresh)
        def call(name, **args):
            result = asyncio.run(server.call_tool('project.' + name, args))
            self.assertTrue(result['ok'], result)
            return result
        page = dict(path='billing/refunds', title='Refunds', body='Borealis settlement protocol for refunds.')
        self.assertFalse(call('wiki_write_page', **page, dry_run=True)['written'])
        self.assertIsNone(monitor.poll_once())
        result = call('wiki_write_page', **page)
        self.assertEqual(result['retrieval_index_state'], 'queued')
        self.assertIn('Borealis', call('wiki_read_page', path='billing/refunds')['page']['body'])
        monitor.poll_once()
        self.assertEqual(summaries[-1]['source_parse_misses'], 1)
        self.assertGreater(summaries[-1]['new_vectors'], 0)
        hits = call('search', text='Borealis settlement protocol')['result']['hits']
        self.assertTrue(any('Borealis' in hit['snippet'] for hit in hits))

    def test_mcp_materialisation_writes_only_the_reviewed_proposal_and_refresh_queues_delta(self):
        import asyncio
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import _bootstrap_and_index_target, _build_embedded_mcp_and_a2a
        from pi_platform.core.sync.version_monitor import PollingProjectVersionMonitor
        from pi_platform.ports import ApprovalRequest
        target = self.root
        service, ready = build_ui_service(repo_root=target, cache_root=self.cache(), defer_runtime=True)
        service._approval = self.boundary
        service._materialise = self.materialise
        monitor = PollingProjectVersionMonitor(target, cache_root=self.cache(),
            on_change=lambda _: _bootstrap_and_index_target(target, service=service, readiness=ready, cache_root=self.cache()))
        monitor.poll_once()
        server, _, _, _ = _build_embedded_mcp_and_a2a(target=target, cache_root=self.cache(), service=service,
                                                      readiness=ready, refresh_requested=monitor.request_refresh)
        proposal = self.stage()
        def issue(action, change_ids=()):
            return self.boundary.issue(ApprovalRequest(action=action, repo_root=str(target), change_ids=change_ids))
        def call(name, **args):
            return asyncio.run(server.call_tool('project.' + name, args))
        manifest = target / 'project-knowledge/manifests/portable-v2.json'
        refused = call('materialize_knowledge', staging_id=proposal['stagingId'], approval_id=issue('refresh_sources'))
        self.assertFalse(refused['ok'], refused)
        self.assertFalse(manifest.exists())
        published = call('materialize_knowledge', staging_id=proposal['stagingId'],
                         approval_id=issue('materialise', (proposal['snapshotId'],)))
        self.assertTrue(published['ok'], published)
        self.assertTrue(manifest.exists())
        monitor.poll_once()
        self.assertIsNone(monitor.poll_once())
        refused = call('refresh_sources', approval_id=issue('materialise'))
        self.assertFalse(refused['ok'], refused)
        self.assertIsNone(monitor.poll_once())
        queued = call('refresh_sources', approval_id=issue('refresh_sources'))
        self.assertEqual(queued, {'ok': True, 'state': 'queued'})
        self.assertIsNotNone(monitor.poll_once())

    def test_published_python_and_maven_relationships_and_pin_conflict(self):
        import asyncio
        from pi_platform.adapters.ui.composition import build_ui_service
        from pi_platform.cli.main import _bootstrap_and_index_target, _build_embedded_mcp_and_a2a

        target = self.root
        (target / 'requirements.txt').write_text(
            'requests==1.0\nrequests==2.0\npytest==8.0\npytest==8.0.0\n'
            'idna==2; os_name == "posix"\nidna==3; os_name == "nt"\n', encoding='utf-8')
        (target / 'pom.xml').write_text(
            '<project><artifactId>example</artifactId><dependencies><dependency>'
            '<groupId>junit</groupId><artifactId>junit</artifactId><version>4.13.2</version>'
            '</dependency></dependencies></project>', encoding='utf-8')
        (target / 'library.py').write_text('def example(): return True\n', encoding='utf-8')
        service, ready = build_ui_service(repo_root=target, cache_root=self.cache(), defer_runtime=True)
        _bootstrap_and_index_target(target, service=service, readiness=ready, cache_root=self.cache())
        server, _, _, _ = _build_embedded_mcp_and_a2a(
            target=target, cache_root=self.cache(), service=service, readiness=ready)

        def call(name, **args):
            result = asyncio.run(server.call_tool('project.' + name, args))
            self.assertTrue(result['ok'], result)
            return result

        for name in ('requests', 'junit:junit'):
            refs = call('find_references', symbol=name)['references']
            self.assertIn('DEPENDS_ON', {row.get('relation', {}).get('family') for row in refs})
        graph = service._retrieval.handle.graph
        for label, relation in (('requirements.txt', 'DEPENDS_ON'), ('library.py', 'CONTAINS')):
            edges = graph.expand(graph.ids_named(label), hops=1).expandedRelations
            self.assertIn(relation, {edge.family for edge in edges})
        conflicts = call('get_conflicts')['conflicts']
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]['relation']['family'], 'CONFLICTS_WITH')
        self.assertEqual(conflicts[0]['citation']['path'], 'requirements.txt')



def load_tests(loader, tests, pattern):
    return unittest.TestSuite(KnowledgeWorkflowTests(name) for name in KnowledgeWorkflowTests.__dict__ if name.startswith('test_'))
