import tempfile
import os
import shutil
from pathlib import Path
import unittest
from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery


class GeneratedWorktreeTests(unittest.TestCase):
    def test_git_ignored_untracked_files_are_not_repository_sources(self):
        import subprocess
        import tempfile
        from pathlib import Path
        from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(['git', 'init', str(root)], check=True, capture_output=True)
            tracked = root / 'tracked-cache.md'
            tracked.write_text('Tracked evidence')
            subprocess.run(['git', '-C', str(root), 'add', tracked.name], check=True, capture_output=True)
            (root / '.gitignore').write_text('*-cache.md\ntmp/\n')
            (root / 'ignored-cache.md').write_text('Ignored evidence')
            (root / 'draft.md').write_text('Work in progress')
            (root / 'tmp').mkdir()
            (root / 'tmp/private.md').write_text('Local evidence')
            entries = {entry.path: entry for entry in RepositorySourceDiscovery().discover(root).entries}
            self.assertIn('tracked-cache.md', entries)
            self.assertIn('draft.md', entries)
            self.assertNotIn('ignored-cache.md', entries)
            self.assertEqual(entries['tmp/private.md'].policy, 'LOCAL_ONLY')

    def test_generated_clones_are_pruned_but_authored_commands_and_worktrees_remain(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            names = ('src/a.java', '.claude/commands/help.md', 'docs/worktrees/guide.md',
                     '.claude/worktrees/copy/src/a.java', 'nested/.claude/worktrees/copy/a.sql',
                     'tmp/.claude/worktrees/copy/a.md', 'tmp/local/source/.claude/worktrees/copy/a.md')
            for name in names:
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('hello')
            self.assertEqual(set(RepositorySourceDiscovery().discover(root).paths()), set(names[:3]))

    @unittest.skipUnless(os.name != 'nt' and shutil.which('bash'), 'Linux Bash launcher fixture')
    def test_url_does_not_claim_index_ready_without_querying_readiness(self):
        import subprocess
        result = subprocess.run(['bash', 'distribution/deployment/url.sh'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Service URL:', result.stdout)
        self.assertIn('/health/ready', result.stdout)
        self.assertNotIn('Ready:', result.stdout)

    @unittest.skipUnless(os.name != 'nt' and shutil.which('bash'), 'Linux browser launcher fixture')
    def test_start_opens_only_the_resolved_url_without_status_text(self):
        import os
        import subprocess
        from tests.test_portable_deployment import _kit_copy, _fake_docker
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw); kit = _kit_copy(raw)
            (kit / 'deployment.env').write_text('PI_CONTROL_PORT=9123\n')
            docker = _fake_docker(root)
            docker.write_text(docker.read_text().replace('exit 0',
                'case "$*" in *"port production 8765"*) printf "%s\\n" "127.0.0.1:9123";; esac\nexit 0'))
            opener = root / 'xdg-open'
            opener.write_text('#!/bin/sh\nprintf "%s" "$1" > "$OPENED_URL"\n')
            opener.chmod(0o755)
            output = root / 'opened-url'
            env = {**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                   'CALLS': str(root / 'calls'), 'OPENED_URL': str(output), 'PI_OPEN_BROWSER': '1',
                   'PI_HOST_CA_MODE': 'off', 'PI_WORKSPACE_MODE': 'bind'}
            result = subprocess.run(['bash', str(kit / 'start.sh')], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text(), 'http://localhost:9123/')

    def test_git_discovery_passes_safe_directory_and_handles_non_utf8_bytes(self):
        from unittest.mock import patch, MagicMock
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / '.git' / 'objects').mkdir(parents=True)
            (root / 'ok.md').write_text('hello')
            fake = MagicMock(stdout=b'ok.md\x00bad\xffname.md\x00', returncode=0)
            with patch('pi_platform.core.ingest.repository_source_discovery.subprocess.run', return_value=fake) as run:
                entries = RepositorySourceDiscovery().discover(root).paths()
            self.assertEqual(entries, ('ok.md',))
            cmd = run.call_args[0][0]
            self.assertIn(f'safe.directory={root.resolve()}', cmd)
