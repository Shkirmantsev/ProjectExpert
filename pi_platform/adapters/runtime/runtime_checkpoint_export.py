"""Restricted local checkpoint CLI used by the host workspace supervisor.

Only completed checkpoints are streamed; input archives are manually extracted
with bounded sizes, exact allowlists and checksum verification before restore.
"""
import argparse
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime, timezone

from pi_platform.core.runtime.runtime_checkpoint import (
    CheckpointError, RuntimeCheckpointService, atomic_json, restore_checkpoint,
    safe_relative, verify_checkpoint,
)
from pi_platform.core.sync.project_lock import ProjectLock
from pi_platform.core.sync.workspace_sync_contract import WorkspaceSyncFence


def extract_checkpoint(stream, destination: Path, *, max_bytes=20 * 1024**3):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    total, count, seen = 0, 0, set()
    try:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            for member in archive:
                rel = safe_relative(member.name)
                count += 1
                if not member.isfile() or member.size < 0 or rel in seen or count > 1_000_000:
                    raise CheckpointError('Unsafe checkpoint archive entry')
                seen.add(rel)
                total += member.size
                if total > max_bytes or (rel == 'checkpoint-manifest.json' and member.size > 16 * 1024**2):
                    raise CheckpointError('Checkpoint archive exceeds limits')
                target = destination / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                os.chmod(target, 0o600)
        return verify_checkpoint(destination, max_bytes=max_bytes)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise


BLOCK_BYTES = 4 * 1024**2
MANIFEST_LIMIT = 48 * 1024**2


def create(target: Path, stream, *, known_blocks=None):
    target = Path(target).resolve()
    cache = target / '.project-intelligence-cache'
    project_id = 'proj-' + hashlib.sha256(str(target).lower().encode()).hexdigest()[:32]
    checkpoint_root = cache / 'checkpoints'
    from ..fs.owned_job_directory import owned_job_directory
    with owned_job_directory(checkpoint_root, '.export-') as temporary:
        with tarfile.open(fileobj=stream, mode='w|', format=tarfile.PAX_FORMAT,
                          bufsize=1024 * 1024, copybufsize=1024 * 1024) as archive:
            blocks = {}
            delivered = set(known_blocks or ())

            def add_bytes(name, data):
                info = tarfile.TarInfo(name)
                info.mode, info.size = 0o600, len(data)
                archive.addfile(info, io.BytesIO(data))

            def emit_blocks(relative, path, size, check_deadline):
                digest = hashlib.sha256()
                entries = []
                remaining = size
                with path.open('rb') as source:
                    while remaining:
                        check_deadline()
                        length = min(BLOCK_BYTES, remaining)
                        data = source.read(length)
                        if len(data) != length:
                            raise CheckpointError('Checkpoint source size changed')
                        block = hashlib.sha256(data).hexdigest()
                        digest.update(data)
                        entries.append(block)
                        if block not in delivered:
                            add_bytes('blocks/' + block, data)
                            delivered.add(block)
                        remaining -= length
                blocks[relative] = entries
                return digest.hexdigest()

            def emit_file(relative, path, size, check_deadline):
                digest = hashlib.sha256()
                with path.open('rb') as source:
                    class HashingReader:
                        def read(self, length):
                            check_deadline()
                            block = source.read(length)
                            digest.update(block)
                            return block
                    info = tarfile.TarInfo(relative)
                    info.mode, info.size = 0o600, size
                    archive.addfile(info, HashingReader())
                return digest.hexdigest()

            def emit_manifest(manifest):
                if known_blocks is None:
                    data = json.dumps(manifest, sort_keys=True).encode()
                    if len(data) > 16 * 1024**2:
                        raise CheckpointError('Oversized checkpoint manifest')
                    add_bytes('checkpoint-manifest.json', data)
                else:
                    if len(manifest['files']) > 200000 or len(delivered) > 615121:
                        raise CheckpointError('Incremental checkpoint exceeds entry limit')
                    data = json.dumps({'schema_version': 2, 'checkpoint': manifest, 'blocks': blocks},
                                      sort_keys=True, separators=(',', ':')).encode()
                    if len(data) > MANIFEST_LIMIT:
                        raise CheckpointError('Oversized incremental checkpoint manifest')
                    add_bytes('checkpoint-v2.json', data)

            with ProjectLock(project_id, root=cache / 'locks').acquire(timeout_seconds=120):
                with WorkspaceSyncFence(target).lease():
                    RuntimeCheckpointService(cache).stream(
                        temporary, emit_file if known_blocks is None else emit_blocks, emit_manifest,
                    )
        atomic_json(cache / 'checkpoint-status.json', {
            'last_checkpoint': datetime.now(timezone.utc).isoformat(), 'error': None,
            'state': 'streamed-awaiting-host-verification',
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    make = sub.add_parser('create')
    make.add_argument('--target', type=Path, default=Path('/repo'))
    make.add_argument('--incremental', action='store_true')
    restore = sub.add_parser('restore')
    restore.add_argument('--inactive-root', required=True, type=Path)
    restore.add_argument('--profile')
    args = parser.parse_args()
    try:
        if args.command == 'create':
            known = None
            if args.incremental:
                raw = sys.stdin.buffer.read(410000 * 65 + 1)
                lines = raw.splitlines()
                if len(lines) > 410000 or any(not re.fullmatch(rb'[a-f0-9]{64}', value) for value in lines):
                    raise CheckpointError('Invalid host checkpoint block list')
                known = {value.decode('ascii') for value in lines}
            create(args.target, sys.stdout.buffer, known_blocks=known)
        else:
            # Caller mounts only a newly created inactive runtime volume.
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'snapshot'
                extract_checkpoint(sys.stdin.buffer, path)
                restore_checkpoint(path, args.inactive_root, profile=args.profile)
        return 0
    except Exception as exc:
        if args.command == 'create':
            try:
                status = args.target / '.project-intelligence-cache' / 'checkpoint-status.json'
                previous = json.loads(status.read_text()) if status.is_file() else {}
                atomic_json(status, {**previous, 'error': str(exc), 'last_attempt': datetime.now(timezone.utc).isoformat()})
            except (OSError, ValueError):
                pass
        print(f'Runtime checkpoint failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
