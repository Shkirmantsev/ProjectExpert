"""Project a published production generation, stage privately, publish root last."""
from contextlib import closing
from itertools import islice
import json
import os
import re
from pathlib import Path
import shutil
import sqlite3
import uuid

from .portable_format import ROOT, PortableSnapshotError, add_record, confined, decode, read_bounded, read_snapshot, sha, snapshot_budget, incremental_spool, write_snapshot
from .portable_snapshot_reader import eligible_path, validate_payload, validate_payload_body, validate_plan, verified_snapshot


def _version(target, *, include_portable=True):
    from pi_platform.core.sync.version_monitor import read_project_version
    from dataclasses import asdict
    return asdict(read_project_version(target, include_portable=include_portable))


def _active(db):
    row = db.execute("SELECT value FROM schema_meta WHERE key='active_job'").fetchone()
    if not row or db.execute('SELECT state FROM index_jobs WHERE job_id=?', row).fetchone() != ('published',):
        raise PortableSnapshotError('No published resumable generation to export')
    if db.execute("SELECT 1 FROM index_stages WHERE job_id=? AND stage='portable-catchup'", row).fetchone():
        raise PortableSnapshotError('Finish the local index update before exporting imported knowledge')
    if _partial_coverage(db, row[0]) and os.environ.get('PI_INDEX_REQUIRE_COMPLETE', '1') != '0':
        raise PortableSnapshotError('Local index has skipped sources; strict Git export requires complete coverage')
    return row[0]


def _partial_coverage(db, generation):
    stage = db.execute("""SELECT total_items,completed_items,failed_items FROM index_stages
        WHERE job_id=? AND stage='sources'""", (generation,)).fetchone()
    if stage and stage[2]:
        return dict(zip(('eligible', 'indexed', 'skipped'), stage))
    return None


def _sources(db, generation):
    return db.execute('''SELECT o.source_id,o.source_hash,o.pipeline_key,o.metadata_key,o.summary_json,o.checksum
        FROM source_outputs o JOIN generation_sources g
        USING(source_id,source_hash,pipeline_key,metadata_key)
        WHERE g.generation=? ORDER BY o.source_id''', (generation,))


def stage_export(target, cache_root, *, include_vectors=False, cap=None):
    """No Git-owned writes; caller serializes against index publication."""
    target, cache_root = Path(target).resolve(), Path(cache_root).resolve()
    from pi_platform.adapters.fs.private_cache import ensure_private_cache
    ensure_private_cache(target, cache_root)
    if cap is None:
        cap = int(os.environ.get('PI_PORTABLE_SHARD_MIB', '8')) * 1024 * 1024
    if not 1024 * 1024 <= cap <= 16 * 1024 * 1024:
        raise PortableSnapshotError('Portable shard cap must be 1 through 16 MiB')
    maximum_total, maximum_files = snapshot_budget()
    # The canonical spool and installed-stage JSON coexist. Estimate both
    # before creating either directory, including float32-to-JSON expansion.
    def size(path):
        return path.stat().st_size if path.is_file() else 0

    production = cache_root / 'indexing-state.sqlite'
    estimate = size(production) + size(production.with_name(production.name + '-wal'))
    if include_vectors:
        vectors = cache_root / 'indexes' / 'embeddings.sqlite'
        estimate += 6 * (size(vectors) + size(vectors.with_name(vectors.name + '-wal')))
    existing_cache = (cache_root / 'portable-work' / 'export-records.sqlite').is_file()
    required = 256 * 1024**2
    if not existing_cache:
        required += 2 * min(maximum_total, estimate)
    available = shutil.disk_usage(cache_root).free
    if available < required:
        raise PortableSnapshotError(f'Insufficient disk space for Git export: need {required} bytes free, have {available}')
    staging = cache_root / 'portable-staging' / uuid.uuid4().hex
    staging.mkdir(parents=True, mode=0o700)
    try:
        return _stage_proposal(target, cache_root, staging, include_vectors, cap,
                               maximum_total, maximum_files)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _stage_proposal(target, cache_root, staging, include_vectors, cap, maximum_total, maximum_files):
    from pi_platform.adapters.runtime.sqlite_ingestion_cache import exclusive_indexer
    from .safe_export_projector import source_reviews
    from .portable_format import encode
    version = _version(target)
    input_version = _version(target, include_portable=False)
    policy_hash = sha(encode(source_reviews(cache_root)))
    knowledge = staging / 'knowledge'
    current = target / 'project-knowledge'
    knowledge.mkdir(mode=0o700)
    from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery
    inventory = {e.path: e for e in RepositorySourceDiscovery.for_cache(cache_root).discover(target).entries}
    source_count = 0
    with exclusive_indexer(cache_root), closing(sqlite3.connect(
            f'{(cache_root / "indexing-state.sqlite").as_uri()}?mode=ro', uri=True)) as production:
        production.execute('BEGIN')
        generation = _active(production)
        coverage = _partial_coverage(production, generation)
        with incremental_spool(cache_root / 'portable-work') as db:
            from .safe_export_projector import project_sources
            reasons, unsupported = project_sources(db, production, generation, inventory, target, cache_root)
            if unsupported:
                reasons['unsupported-source'] = unsupported
            excluded_count = sum(reasons.values())
            for sid, digest, key, metadata, summary, checksum in _sources(production, generation):
                allowed = not db.execute('SELECT reason FROM admission WHERE sid=?', (sid,)).fetchone()[0]
                if not allowed:
                    continue
                if sha(summary) != checksum:
                    raise PortableSnapshotError('Production source summary checksum mismatch')
                body = json.loads(summary)
                addresses = body['addresses']
                path = sid.removeprefix('repo:')
                add_record(db, 'source', sid, {'path': path, 'policy': inventory[path].policy or '',
                           'sourceHash': digest, 'pipelineKey': key, 'metadataKey': metadata,
                           'summary': bytes(summary).decode('utf-8')})
                for address in addresses:
                    if db.execute("SELECT 1 FROM records WHERE kind='payload' AND id=?", (address,)).fetchone():
                        continue
                    row = production.execute('''SELECT p.payload,p.checksum FROM canonical_payloads p
                        JOIN source_payload_membership m USING(address)
                        WHERE m.source_id=? AND m.source_hash=? AND m.pipeline_key=? AND m.metadata_key=? AND address=?''',
                        (sid, digest, key, metadata, address)).fetchone()
                    if row is None or sha(row[0]) != row[1] or sha(row[0]) != address:
                        raise PortableSnapshotError('Incomplete/corrupt production source payload')
                    validate_payload(row[0], local_root=target)
                    add_record(db, 'payload', address, {'raw': bytes(row[0]).decode('utf-8')})
                source_count += 1
            from .checked_context import project_contexts
            context_count = project_contexts(db, production, generation)
            if not source_count and not context_count:
                shutil.rmtree(staging)
                return {'state': 'no-exportable-sources', 'sources': 0,
                        'excludedSourceCount': excluded_count, 'excludedReasonCounts': reasons,
                        'completeForLocalIndex': False,
                        'cleanupRequired': (target / 'project-knowledge' / ROOT).exists(),
                        'message': 'No shareable sources; review any retained generated files and Git history'}
            if include_vectors:
                _export_vectors(db, cache_root)
            descriptor = write_snapshot(db, knowledge, cap=cap, max_total=maximum_total, max_files=maximum_files,
                reuse_from=current, source_coverage=coverage, scope=({'kind': 'checked-context-and-complete-sources', 'policyVersion': 'safe-source-export/2',
                       'exportedSourceCount': source_count, 'safeContextCount': context_count, 'completeForExportableScope': True}
                       if context_count else {'kind': 'eligible-sources-only', 'policyVersion': 'safe-source-export/1',
                       'exportedSourceCount': source_count, 'completeForExportableScope': True}))
            validate_plan(db, descriptor)
        verified = read_snapshot(knowledge, None, max_total=maximum_total, max_files=maximum_files, reuse_from=current)
        if verified['snapshotId'] != descriptor['snapshotId']:
            raise PortableSnapshotError('Staged portable snapshot differs from the verified records')
        if (version != _version(target) or input_version != _version(target, include_portable=False)
                or generation != _active(production) or policy_hash != sha(encode(source_reviews(cache_root)))):
            raise PortableSnapshotError('Source version moved during portable export')
    staged_bytes = sum((knowledge / path).stat().st_size for path in verified['paths']
                       if (knowledge / path).is_file())
    proposal = {'stagingId': staging.name, 'snapshotId': descriptor['snapshotId'],
                'securityPolicyHash': policy_hash,
                'generation': generation, 'version': version,
                'inputVersion': input_version, 'reuseInstalled': True, 'sources': source_count, 'safeContextCount': context_count,
                'excludedSources': [], 'excludedSourceCount': excluded_count,
                'excludedReasonCounts': reasons, 'completeForLocalIndex': excluded_count == 0 and coverage is None,
                **({'sourceCoverage': coverage} if coverage else {}),
                'completeForExportableScope': True, 'vectors': include_vectors,
                'totalBytes': verified['totalBytes'], 'fileCount': verified['fileCount'],
                'stagedBytes': staged_bytes, 'reusedBytes': verified['totalBytes'] - staged_bytes}
    from pi_platform.core.canonical.durable_write import atomic_write_bytes
    from .portable_format import encode
    atomic_write_bytes(staging / 'proposal.json', encode(proposal))
    return {**proposal, 'changedPaths': changed_paths(knowledge, current, verified['paths'], reuse_installed=True)}


def _export_vectors(db, cache_root):
    from pi_platform.adapters.runtime.sqlite_vector_record_store import SqliteVectorRecordStore
    from .portable_vectors import encode_record
    path = cache_root / 'indexes' / 'embeddings.sqlite'
    if not path.exists():
        raise PortableSnapshotError('No production vector store')
    # Choose the same effective contextual projection as production, independent
    # of payload address order. Never export a stale vector merely because its
    # raw content hash matches (context can change without changing raw text).
    db.execute('CREATE TEMP TABLE vector_chunks(id TEXT PRIMARY KEY,content_hash TEXT,text_hash TEXT,preferred INTEGER)')
    db.execute('CREATE TEMP TABLE pdf_vector_chunks(id TEXT PRIMARY KEY,image_hash TEXT)')
    from .safe_export_projector import source_reviews
    reviews = source_reviews(cache_root)
    for (raw,) in db.execute("SELECT body FROM records WHERE kind='payload'"):
        body = json.loads(json.loads(raw)['body']['raw'])
        body = body.get('chunk', body)
        if body.get('kind') == 'media_source':
            source_path = body.get('metadata', {}).get('sourcePath')
            if reviews.get(source_path) != {'sourceHash': body['contentHash'], 'classification': 'public'}:
                continue  # Opaque pixel embeddings cannot be checked as text.
            db.execute('INSERT INTO vector_chunks VALUES(?,?,?,?)',
                (body['id'], body['contentHash'], body['retrievalTextHash'], 0))
            continue
        if not body.get('rawText') or not body.get('id'):
            continue
        contextual = body.get('metadata', {}).get('extensions', {}).get('retrieval_text')
        text = contextual or body.get('contextualText') or body['rawText']
        if str(body.get('metadata', {}).get('sourcePath', '')).lower().endswith('.pdf'):
            descriptor = body.get('metadata', {}).get('extensions', {}).get('pdf_asset')
            if descriptor and reviews.get(descriptor['sourcePath']) != {'sourceHash': descriptor['sourceHash'], 'classification': 'public'}:
                continue  # Keep uninspectable figure embeddings in the local cache.
            db.execute('INSERT OR REPLACE INTO pdf_vector_chunks VALUES(?,?)',
                       (body['id'], descriptor['byteHash'] if descriptor else None))
        db.execute('''INSERT INTO vector_chunks VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            content_hash=excluded.content_hash,text_hash=excluded.text_hash,preferred=excluded.preferred
            WHERE excluded.preferred>vector_chunks.preferred''',
            (body['id'], body['contentHash'], sha(text.encode()), int(bool(contextual))))
    has_contexts = bool(db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='context_vectors'").fetchone())
    if has_contexts:
        db.execute('INSERT INTO vector_chunks SELECT id,text_hash,text_hash,0 FROM context_vectors')
    query = ('SELECT v.id,v.content_hash,v.text_hash,c.original_id,c.original_content FROM vector_chunks v '
             'LEFT JOIN context_vectors c ON c.id=v.id ORDER BY v.id' if has_contexts else
             'SELECT id,content_hash,text_hash,NULL,NULL FROM vector_chunks ORDER BY id')
    with closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)) as vectors:
        vectors.execute('BEGIN')
        projection_table = vectors.execute("SELECT 1 FROM sqlite_master WHERE name='portable_pdf_projections'").fetchone()
        chunks = iter(db.execute(query))
        while batch := list(islice(chunks, 256)):
            ids = sorted({original_id or cid for cid, _, _, original_id, _ in batch})
            placeholders = ','.join('?' for _ in ids)
            rows = vectors.execute(f'''SELECT chunk_id,embedding_profile_hash,content_hash,
                model_revision,dimension,normalization,vector_payload,
                created_from_retrieval_text_hash,created_at FROM embeddings
                WHERE chunk_id IN ({placeholders}) ORDER BY chunk_id,embedding_profile_hash''', ids)
            by_chunk = {}
            for row in rows:
                by_chunk.setdefault(row[0], []).append(row)
            for cid, content_hash, text_hash, original_id, original_content in batch:
                context_projection = original_id is not None
                original_id = original_id or cid
                original_content = original_content or content_hash
                matches = 0
                for row in by_chunk.get(original_id, ()):
                    record = SqliteVectorRecordStore._record_from_row(row)
                    profile = record.embedding_profile_hash
                    if record.content_hash != original_content:
                        continue
                    if context_projection:
                        if record.created_from_retrieval_text_hash != text_hash:
                            continue  # Opaque pixels or different contextual input stay local.
                        from dataclasses import replace
                        record = replace(record, chunk_id=cid, content_hash=content_hash)
                    body = encode_record(record)
                    if record.created_from_retrieval_text_hash != text_hash:
                        pdf = db.execute('SELECT image_hash FROM pdf_vector_chunks WHERE id=?', (cid,)).fetchone()
                        projection = vectors.execute('SELECT body FROM portable_pdf_projections WHERE chunk_id=? AND profile=? AND projection_hash=?',
                            (cid, profile, record.created_from_retrieval_text_hash)).fetchone() if projection_table and pdf else None
                        if projection is None:
                            continue
                        value = json.loads(projection[0])
                        from .portable_pdf_vectors import validate_projection
                        validate_projection(value, canonical_hash=text_hash, image_hash=pdf[0], expected=record.created_from_retrieval_text_hash)
                        body['projection'] = value
                    validate_payload_body({key: value for key, value in body.items() if key != 'vector'})
                    add_record(db, 'vector', profile + ':' + cid, body)
                    matches += 1
                if not matches and not context_projection:
                    raise PortableSnapshotError('No exact retrieval-text vector for an eligible chunk; use standard mode')


def changed_paths(staged, current, paths, *, reuse_installed=False):
    changed = []
    for relative in paths:
        path = confined(staged, relative)
        existing = confined(current, relative)
        if reuse_installed and relative != ROOT and not path.exists() and existing.exists():
            continue
        if not existing.exists() or read_bounded(existing) != read_bounded(path):
            changed.append(relative)
    return changed


def _immutable_bytes(root, relative, cap):
    from .portable_format import ATTRIBUTES
    raw = read_bounded(confined(root, relative), cap)
    expected = ATTRIBUTES.get(relative)
    if (expected is not None and raw != expected) or (expected is None and sha(raw) != Path(relative).stem):
        raise PortableSnapshotError('Portable immutable file changed during publication')
    return raw


def _verify_installed_files(root, report):
    # Semantic contracts were already verified in the private spool. Exact byte
    # hashes prove installed files have the same contracts without reparsing and
    # rebuilding a second/third SQLite verification spool for a large corpus.
    for relative in report['paths']:
        if relative != ROOT:
            _immutable_bytes(root, relative, report['fileCap'])


def _audit_retained_files(current, proposed_paths, inventory, cache_root, proposed_records, *, retired=()):
    """A safe new root does not sanitize old unreferenced worktree objects."""
    from pi_platform.core.sync.export_policy import sensitive_text, sensitive_file
    from .safe_export_projector import source_reviews
    reviews = source_reviews(cache_root)
    restricted = {}
    def is_restricted(name):
        if name not in restricted:
            entry = inventory.get(name)
            restricted[name] = (reviews.get(name, {}).get('classification') == 'confidential' or
                bool(entry and (not eligible_path(name, entry.policy) or sensitive_file(confined(current.parent, name)))))
        return restricted[name]
    maximum_total, maximum_files = snapshot_budget()
    total = count = 0
    for family in ('objects', 'chunks', 'graph', 'sources', 'vectors', 'manifests'):
        directory = current / family
        if directory.is_symlink():
            raise PortableSnapshotError('Linked generated tree requires operator remediation')
        if not directory.exists():
            continue
        for path in directory.rglob('*'):
            if path.is_symlink():
                raise PortableSnapshotError('Linked generated tree requires operator remediation')
            if not path.is_file():
                continue
            relative = path.relative_to(current).as_posix()
            if relative in proposed_paths or path.name == '.gitattributes':
                continue
            count += 1
            raw = read_bounded(confined(current, relative))
            total += len(raw)
            if count > maximum_files or total > maximum_total:
                raise PortableSnapshotError('Retained generated tree exceeds audit budget')
            if path.suffix not in {'.json', '.jsonl', '.yaml', '.yml'} or sensitive_text(raw.decode('utf-8', errors='replace')):
                raise PortableSnapshotError('Retained generated files require reviewed cleanup; inspect Git history and rotate exposed credentials')
            if path.suffix not in {'.json', '.jsonl'}:
                continue
            try:
                for line in (raw.splitlines() if path.suffix == '.jsonl' else [raw]):
                    value = json.loads(line)
                    envelope = value.get('body', value)
                    if value.get('kind') == 'source':
                        name = envelope.get('path')
                        if is_restricted(name):
                            raise PortableSnapshotError('Retained generated files contain newly restricted sources; reviewed cleanup and Git-history remediation required')
                    elif value.get('kind') == 'context':
                        from .checked_context import validate_context
                        validate_context(value['id'], envelope)
                        name = envelope['path']; entry = inventory.get(name)
                        if (reviews.get(name, {}).get('classification') == 'confidential'
                                or entry and not eligible_path(name, entry.policy)):
                            raise PortableSnapshotError('Retained context now has a restricted source policy; owner cleanup required')
                    elif value.get('kind') == 'payload':
                        payload = validate_payload(envelope['raw'].encode())
                        payload = payload.get('chunk', payload)
                        name = payload.get('metadata', {}).get('sourcePath')
                        if name and is_restricted(name):
                            raise PortableSnapshotError('Retained derived records require reviewed cleanup')
                    elif value.get('kind') == 'vector':
                        from .portable_vectors import decode_record
                        vector = decode_record(envelope)
                        if relative in retired:
                            continue  # Formerly owned vector leaves with the old snapshot.
                        row = proposed_records.execute('SELECT content_hash,text_hash FROM chunks WHERE id=?', (vector.chunk_id,)).fetchone()
                        if row is None or row[0] != vector.content_hash:
                            raise PortableSnapshotError('Retained vector ownership is no longer verified; reviewed cleanup required')
                        if row[1] != vector.created_from_retrieval_text_hash:
                            pdf = proposed_records.execute('SELECT image_hash FROM pdf_chunks WHERE id=?', (vector.chunk_id,)).fetchone()
                            if pdf is None:
                                raise PortableSnapshotError('Retained vector projection requires reviewed cleanup')
                            from .portable_pdf_vectors import validate_projection
                            validate_projection(envelope.get('projection'), canonical_hash=row[1], image_hash=pdf[0],
                                                expected=vector.created_from_retrieval_text_hash)
                    elif value.get('kind') != 'vector' and 'children' not in value:
                        validate_payload(line)
            except (ValueError, KeyError, TypeError) as exc:
                raise PortableSnapshotError('Retained generated files require reviewed cleanup; previous Git history is unchanged') from exc


def _retired_paths(current, cache_root, keep):
    """Only retire byte-verified objects owned by an installed snapshot."""
    root = confined(current, ROOT)
    if not root.is_file():
        return set()
    owned = set()
    max_total, max_files = snapshot_budget()
    try:
        # The previous root and pages bind names by SHA. Read individual
        # objects only when their paths are candidates for deletion.
        report = read_snapshot(current, None, max_total=max_total, max_files=max_files, verify_shards=False)
    except (OSError, PortableSnapshotError):
        return owned
    owned.update(report['paths'])
    marker = cache_root / 'portable-prune' / (report['snapshotId'] + '.json')
    try:
        pending = decode(read_bounded(confined(marker.parent, marker.name)))
    except FileNotFoundError:
        pending = []
    if not isinstance(pending, list) or len(pending) > max_files:
        raise PortableSnapshotError('Invalid portable cleanup receipt')
    owned.update(path for path in pending if isinstance(path, str))
    retired = set()
    for relative in owned - keep:
        if _is_retirable(relative) and confined(current, relative).exists():
            _immutable_bytes(current, relative, 16 * 1024**2)
            retired.add(relative)
    return retired


def _is_retirable(relative):
    return bool(re.fullmatch(
        r'(?:objects/portable-v2/[a-f0-9]{64}\.jsonl|manifests/portable-v2/[a-f0-9]{64}\.json)',
        relative,
    ))


def _prune_retired(current, root_raw, retired, marker):
    from pi_platform.core.canonical.durable_write import sync_parent_directories
    removed = []
    touched = set()
    for relative in sorted(retired):
        if read_bounded(confined(current, ROOT)) != root_raw:
            break
        try:
            path = confined(current, relative)
            if path.exists():
                _immutable_bytes(current, relative, 16 * 1024**2)
                path.unlink()
                touched.add(path.parent)
            removed.append(relative)
        except (OSError, PortableSnapshotError):
            continue
    try:
        for directory in touched:
            sync_parent_directories(directory / '.portable-prune')
    except OSError:
        return []  # Keep the durable cleanup receipt for verification on retry.
    if len(removed) == len(retired):
        marker.unlink(missing_ok=True)
    return removed


def publish_export(target, cache_root, staging_id, *, authorize):
    """Authorize exact verified content, recheck version, install root LAST.

    Immutable files are harmless if interrupted. The previous root's referenced
    files remain untouched until the new root is durable. Unowned files still require review.
    """
    from pi_platform.adapters.runtime.sqlite_ingestion_cache import exclusive_indexer
    from pi_platform.core.canonical.durable_write import atomic_write_bytes
    target, cache_root = Path(target).resolve(), Path(cache_root).resolve()
    if not isinstance(staging_id, str) or not re.fullmatch('[a-f0-9]{32}', staging_id):
        raise PortableSnapshotError('Invalid portable staging ID')
    staging = cache_root / 'portable-staging' / staging_id
    proposal = decode(read_bounded(confined(staging, 'proposal.json')))
    knowledge, current = staging / 'knowledge', target / 'project-knowledge'
    with exclusive_indexer(cache_root), closing(sqlite3.connect(
            f'{(cache_root / "indexing-state.sqlite").as_uri()}?mode=ro', uri=True)) as production:
        reuse_installed = proposal.get('reuseInstalled') is True
        with verified_snapshot(knowledge, cache_root, reuse_from=current if reuse_installed else None,
                               reuse_records=True) as (records, report):
            from .safe_export_projector import source_reviews
            from .portable_format import encode
            if proposal.get('securityPolicyHash') != sha(encode(source_reviews(cache_root))):
                raise PortableSnapshotError('Source security policy moved; restage current generation')
            from pi_platform.core.ingest.repository_source_discovery import RepositorySourceDiscovery
            inventory = {e.path: e for e in RepositorySourceDiscovery.for_cache(cache_root).discover(target).entries}
            for (raw,) in records.execute("SELECT body FROM records WHERE kind='source'"):
                body = json.loads(raw)['body']
                entry = inventory.get(body['path'])
                if entry is None or entry.content_hash != body['sourceHash'] or (entry.policy or '') != (body['policy'] or ''):
                    raise PortableSnapshotError('Stale portable source checkout; restage current generation')
            root_raw = read_bounded(confined(knowledge, ROOT))
            if proposal['snapshotId'] != report['snapshotId']:
                raise PortableSnapshotError('Portable proposal identity mismatch')
            if report.get('sourceCoverage') != _partial_coverage(production, _active(production)):
                raise PortableSnapshotError('Portable proposal source coverage changed')
            keep = set(report['paths'])
            retired = _retired_paths(current, cache_root, keep)
            _audit_retained_files(current, keep, inventory, cache_root, records, retired=retired)
        authorize(report['snapshotId'])
        publication_version = _version(target)
        if proposal['version'] != publication_version or proposal['generation'] != _active(production):
            # Identical current root is an idempotent retry after successful publish.
            if not (proposal['generation'] == _active(production)
                    and proposal.get('inputVersion') == _version(target, include_portable=False)
                    and (current / ROOT).exists()
                    and read_bounded(confined(current, ROOT)) == read_bounded(confined(knowledge, ROOT))):
                raise PortableSnapshotError('Stale portable proposal; reindex/stage current source version')
        paths = changed_paths(knowledge, current, report['paths'], reuse_installed=reuse_installed)
        # Preflight every path before writes; protect operator Git attributes.
        # Hash-addressed corrupt files may be restored from the verified stage.
        for relative in paths:
            existing = confined(current, relative)
            if relative.endswith('.gitattributes') and existing.exists():
                raise PortableSnapshotError('Existing portable Git attributes conflict')
        for relative in paths:
            if relative == ROOT:
                continue
            path = confined(current, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(path, _immutable_bytes(knowledge, relative, report["fileCap"]))
        # Verify the installed immutable tree against the proposed root BEFORE
        # replacing the pointer. This also catches staging edits during copying.
        _verify_installed_files(current, report)
        authorize(report['snapshotId'])
        if (publication_version != _version(target) or
                proposal.get('securityPolicyHash') != sha(encode(source_reviews(cache_root)))):
            raise PortableSnapshotError('Checkout moved during portable publication')
        marker = cache_root / 'portable-prune' / (report['snapshotId'] + '.json')
        if retired:
            marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write_bytes(confined(marker.parent, marker.name), encode(sorted(retired)))
        if ROOT in paths:
            path = confined(current, ROOT)
            previous = read_bounded(path) if path.exists() else None
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                atomic_write_bytes(path, root_raw)
                if read_bounded(path) != root_raw:
                    raise PortableSnapshotError("Portable root changed after replacement")
            except BaseException:
                # Never overwrite a concurrent external checkout while rolling
                # back our own pointer. All previous immutable files are retained.
                if path.exists() and read_bounded(path) == root_raw:
                    if previous is not None:
                        atomic_write_bytes(path, previous)
                    else:
                        path.unlink()
                raise
        removed = _prune_retired(current, root_raw, retired, marker) if retired else []
    return {**proposal, 'changedPaths': [*paths, *removed], 'removedPaths': removed,
            'cleanupPending': len(removed) != len(retired), 'published': True}
