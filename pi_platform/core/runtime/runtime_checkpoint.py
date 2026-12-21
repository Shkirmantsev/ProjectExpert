"""Generation-coordinated, credential-free derived-runtime checkpoints."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
import time

SCHEMA_VERSION = 1
# Deliberately exclude HOME, settings/chat keys, model assets and arbitrary files.
DERIVED_FILES = frozenset({
    'runtime.db', 'embeddings.sqlite', 'index.json', 'wal.jsonl', 'documents-v2.sqlite',
    'ingestion.json', 'source-inventory.json', 'workspace-index.json', 'indexing-state.sqlite',
})
DERIVED_TREES = frozenset({'objects', 'indexes', 'runtime-state', 'document-assets', 'dense', 'graph'})


class CheckpointError(RuntimeError):
    pass


def product_version():
    try:
        return version('pi-platform')
    except PackageNotFoundError:
        return '0.1.0'


def atomic_json(path: Path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.checkpoint-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == 'posix':
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sync_directories(root: Path):
    if os.name != 'posix':
        return
    paths = [p for p in Path(root).rglob('*') if p.is_dir()] + [Path(root)]
    for path in sorted(paths, key=lambda p: len(p.parts), reverse=True):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def safe_relative(raw: str) -> str:
    path = PurePosixPath(raw)
    if (not raw or '\\' in raw or ':' in raw or '\x00' in raw or path.is_absolute()
            or any(p in {'', '.', '..'} for p in raw.split('/'))):
        raise CheckpointError('Unsafe checkpoint path')
    return path.as_posix()


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def _allowed(relative):
    parts = PurePosixPath(relative).parts
    return (relative in DERIVED_FILES or parts[0] in DERIVED_TREES) and not (
        relative.endswith(('-wal', '-shm', '.tmp', '.lock')) or '.tmp' in parts
    )


_GRAPH_SHARD = re.compile(r'indexes/graph/[0-9a-f]{64}/(?:nodes|edges)/[0-9a-f]{2}/shard[.]jsonl')
_GRAPH_MANIFEST = re.compile(r'indexes/graph/[0-9a-f]{64}/ready[.]json')
_EXACT_ARTIFACT = re.compile(r'indexes/exact/[0-9a-f]{64}[.]sqlite')


def _checkpoint_artifacts(root):
    """Use published pointers only; leave legacy checkpoint layout intact."""
    state = root / 'indexing-state.sqlite'
    if not state.is_file() or state.is_symlink() or state.stat().st_nlink != 1:
        return None
    with closing(sqlite3.connect(state.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='artifact_manifests'").fetchone():
            return None
        active = db.execute("SELECT value FROM schema_meta WHERE key='active_job'").fetchone()
        if active is None:
            return None
        kept = {}
        for name, path in db.execute("""SELECT artifact_name, relative_path FROM artifact_manifests
            WHERE state='ready' AND generation IN (
                SELECT value FROM schema_meta WHERE key IN ('active_job', 'previous_job')
                UNION SELECT job_id FROM publication_intents WHERE state='prepared')"""):
            if name == 'graph' and _GRAPH_MANIFEST.fullmatch(path):
                kept.setdefault('graph', set()).add(PurePosixPath(path).parent.name)
            elif name == 'exact' and _EXACT_ARTIFACT.fullmatch(path):
                kept.setdefault('exact', set()).add(PurePosixPath(path).name)
        return kept


def _files(root):
    selected, graph_links = [], {}
    kept = _checkpoint_artifacts(root) or {}
    for name in sorted(DERIVED_FILES | DERIVED_TREES):
        path = root / name
        if path.is_symlink():
            raise CheckpointError('Linked runtime artifact')
        candidates = sorted(path.rglob('*')) if path.is_dir() else [path]
        for candidate in candidates:
            if candidate.is_symlink():
                raise CheckpointError('Linked runtime artifact')
            if not candidate.is_file():
                continue
            relative = candidate.relative_to(root)
            if not _allowed(relative.as_posix()):
                continue
            stat = candidate.stat()
            if stat.st_nlink != 1:
                if not _GRAPH_SHARD.fullmatch(relative.as_posix()):
                    raise CheckpointError('Hard-linked runtime artifact')
                key = (stat.st_dev, stat.st_ino)
                count, links = graph_links.get(key, (0, stat.st_nlink))
                if links != stat.st_nlink:
                    raise CheckpointError('Runtime artifact links changed during checkpoint')
                graph_links[key] = (count + 1, links)
            parts = relative.parts
            if len(parts) >= 3 and parts[0] == 'indexes' and parts[1] in kept and parts[2] not in kept[parts[1]]:
                continue
            selected.append(candidate)
    if any(count != links for count, links in graph_links.values()):
        raise CheckpointError('Graph shard has a hard link outside the workspace indexes')
    return selected


def _file_size(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


class RuntimeCheckpointService:
    """Caller holds the project writer lock for the complete checkpoint.

    SQLite write barriers cover all databases together. Separate reader
    connections use online backup while those barriers prevent changing any
    database in the set. File fingerprints and the active bundle are checked
    again before completion. Unsupported mutable files fail closed.
    """
    def __init__(self, cache_root: Path, *, max_bytes=20 * 1024**3, timeout=120):
        self.cache_root = Path(cache_root)
        self.max_bytes = max_bytes
        self.timeout = timeout

    def create(self, destination: Path) -> Path:
        with self._exclusive_checkpoint():
            return self._create_locked(destination)

    def stream(self, temporary: Path, emit_file, emit_manifest) -> None:
        """Stream a v1 backup, staging only databases that still need WAL pages."""
        with self._exclusive_checkpoint():
            self._create_locked(temporary / 'snapshot', emit_file=emit_file, emit_manifest=emit_manifest)

    @contextmanager
    def _exclusive_checkpoint(self):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import exclusive_indexer, IndexingStateError
        # Match indexing/restore exclusion, including the first builder that has
        # not created indexing-state.sqlite yet. Callers hold ProjectLock first;
        # source builders release this lock before checkpoint export is invoked.
        try:
            with exclusive_indexer(self.cache_root):
                if (self.cache_root / 'gc-in-progress.json').exists():
                    raise CheckpointError('Complete interrupted canonical GC before checkpoint export')
                if (self.cache_root / 'restore-in-progress.json').exists():
                    raise CheckpointError('Interrupted indexing state restore; finish restore before checkpoint export')
                yield
        except IndexingStateError as exc:
            raise CheckpointError(str(exc)) from exc

    def _create_locked(self, destination: Path, *, emit_file=None, emit_manifest=None) -> Path:
        from ..sync.version_snapshot import RuntimeSnapshotService
        snapshot = RuntimeSnapshotService(cache_root=self.cache_root).read_snapshot()
        if snapshot is None:
            raise CheckpointError('No published runtime generation to checkpoint')
        destination = Path(destination)
        if destination.exists() or destination.is_symlink():
            raise CheckpointError('Checkpoint destination must be new')
        readiness_path = self.cache_root / 'readiness.json'
        if readiness_path.is_file():
            ready = json.loads(readiness_path.read_text())
            if not ready.get('consistent') or ready.get('in_progress'):
                raise CheckpointError('Runtime is not ready for a checkpoint')
        files = _files(self.cache_root)
        def fingerprint(path):
            info = path.stat()
            return info.st_size, info.st_mtime_ns

        before = {path: fingerprint(path) for path in files}
        if sum(size for size, _ in before.values()) > self.max_bytes:
            raise CheckpointError('Checkpoint exceeds byte limit')
        databases = []
        for path in files:
            with path.open('rb') as stream:
                if stream.read(16) == b'SQLite format 3\x00':
                    databases.append(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='.incomplete-', dir=destination.parent))
        started = time.monotonic()
        try:
            with ExitStack() as stack:
                # Sorted acquisition and a bounded timeout avoid waiting forever
                # on a non-cooperating writer. All connections close on failure.
                sqlite_copies = set(databases)
                for path in databases:
                    connection = sqlite3.connect(path, timeout=min(1 if emit_file else 5, self.timeout))
                    stack.callback(connection.close)
                    if emit_file is not None:
                        # Fold committed WAL pages into the main file where no
                        # reader pins the WAL. Verify again under the write lock.
                        connection.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    connection.execute('BEGIN IMMEDIATE')
                    if emit_file is not None and _file_size(path.with_name(path.name + '-wal')) == 0:
                        if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                            raise CheckpointError('SQLite checkpoint integrity failure')
                        sqlite_copies.remove(path)
                        before[path] = fingerprint(path)
                copies = sqlite_copies if emit_file is not None else set(files)
                if copies:
                    copy_sizes = [before[path][0] + _file_size(path.with_name(path.name + '-wal'))
                                  for path in copies]
                    required = (max(copy_sizes) if emit_file is not None else sum(copy_sizes)) + 32 * 1024**2
                    available = shutil.disk_usage(temporary).free
                    if available < required:
                        raise CheckpointError(f'Insufficient disk space for runtime checkpoint: need {required} bytes free, have {available}')
                records = {}
                total = 0

                def check_deadline():
                    if time.monotonic() - started > self.timeout:
                        raise CheckpointError('Checkpoint deadline exceeded')

                for path in files:
                    check_deadline()
                    rel = path.relative_to(self.cache_root).as_posix()
                    output = path
                    if path in copies:
                        output = temporary / rel
                        output.parent.mkdir(parents=True, exist_ok=True)
                        if path in sqlite_copies:
                            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as source:
                                with closing(sqlite3.connect(output)) as target:
                                    source.backup(target, pages=256, progress=lambda *_: check_deadline())
                                    target.execute('PRAGMA journal_mode=DELETE')
                                    if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                                        raise CheckpointError('SQLite checkpoint integrity failure')
                        else:
                            shutil.copyfile(path, output)
                    size = output.stat().st_size
                    total += size
                    if total > self.max_bytes:
                        raise CheckpointError('Checkpoint exceeds byte limit')
                    if emit_file is not None:
                        checksum = emit_file(rel, output, size, check_deadline)
                        if path in copies:
                            output.unlink()
                    else:
                        os.chmod(output, 0o600)
                        with output.open('r+b') as stream:
                            os.fsync(stream.fileno())
                        checksum = digest(output)
                    records[rel] = {'size': size, 'sha256': checksum}
                after = _files(self.cache_root)
                if set(after) != set(files) or any(
                    fingerprint(p) != before[p]
                    for p in files if p not in sqlite_copies
                ):
                    raise CheckpointError('Runtime files changed during checkpoint')
                if RuntimeSnapshotService(cache_root=self.cache_root).read_snapshot() != snapshot:
                    raise CheckpointError('Active generation changed during checkpoint')
                active = snapshot.active
                manifest = {
                    'schema_version': SCHEMA_VERSION, 'product_version': product_version(),
                    'created_at': datetime.now(timezone.utc).isoformat(),
                    'generation': active.active_index_generation,
                    'embedding_profile': active.embedding_profile_identity,
                    'files': records,
                }
                if emit_manifest is not None:
                    emit_manifest(manifest)
                    return destination
                atomic_json(temporary / 'checkpoint-manifest.json', manifest)
                verify_checkpoint(temporary, max_bytes=self.max_bytes)
                sync_directories(temporary)
                os.replace(temporary, destination)
                if os.name == 'posix':
                    descriptor = os.open(destination.parent, os.O_RDONLY)
                    try: os.fsync(descriptor)
                    finally: os.close(descriptor)
            return destination
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


def verify_checkpoint(root: Path, *, max_bytes=20 * 1024**3, profile=None):
    root = Path(root)
    path = root / 'checkpoint-manifest.json'
    if root.is_symlink() or path.is_symlink():
        raise CheckpointError('Linked checkpoint')
    if path.stat().st_size > 16 * 1024**2:
        raise CheckpointError('Oversized checkpoint manifest')
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('schema_version') != SCHEMA_VERSION or manifest.get('product_version') != product_version():
        raise CheckpointError('Incompatible checkpoint schema or product version')
    if profile is not None and manifest.get('embedding_profile') != profile:
        raise CheckpointError('Incompatible embedding profile; rebuild required')
    if not manifest.get('generation') or not isinstance(manifest.get('files'), dict):
        raise CheckpointError('Missing checkpoint generation/files')
    total = 0
    expected = {'checkpoint-manifest.json'}
    for raw, record in manifest['files'].items():
        rel = safe_relative(raw)
        if not _allowed(rel):
            raise CheckpointError('Unapproved runtime checkpoint artifact')
        file = root / rel
        if any(p.is_symlink() for p in [file, *file.parents] if p != root.parent):
            raise CheckpointError('Linked checkpoint artifact')
        size = file.stat().st_size
        total += size
        if total > max_bytes or size != record['size'] or digest(file) != record['sha256']:
            raise CheckpointError('Checkpoint size/checksum mismatch')
        expected.add(rel)
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    if actual != expected:
        raise CheckpointError('Checkpoint contains unlisted files')
    from ..sync.version_snapshot import RuntimeSnapshotService
    snapshot = RuntimeSnapshotService(cache_root=root).read_snapshot()
    if snapshot is None or snapshot.active.active_index_generation != manifest['generation'] or snapshot.active.embedding_profile_identity != manifest['embedding_profile']:
        raise CheckpointError('Checkpoint does not match its active generation')
    return manifest


def restore_checkpoint(source: Path, inactive_root: Path, *, profile=None):
    """Restore only into an empty, inactive directory; never overwrite live state."""
    manifest = verify_checkpoint(source, profile=profile)
    inactive_root = Path(inactive_root)
    if inactive_root.is_symlink() or (inactive_root.exists() and any(inactive_root.iterdir())):
        raise CheckpointError('Restore requires an empty inactive runtime volume')
    inactive_root.mkdir(parents=True, exist_ok=True)
    copied = []
    try:
        for rel in manifest['files']:
            target = inactive_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(source) / rel, target)
            os.chmod(target, 0o600)
            with target.open('r+b') as stream:
                os.fsync(stream.fileno())
            copied.append(target)
        # The restored runtime must rebuild readiness under the actual current
        # source and model configuration; credentials are never restored.
        sync_directories(inactive_root)
        atomic_json(inactive_root / 'restored-checkpoint.json', {
            'generation': manifest['generation'], 'embedding_profile': manifest['embedding_profile'],
        })
    except Exception:
        for path in copied:
            path.unlink(missing_ok=True)
        raise
    return manifest
