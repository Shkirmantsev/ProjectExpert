"""Build a candidate retrieval runtime from real repository sources.

Canonical files are read-only. Parsed chunks are reused across model switches;
vectors are persisted by embedding profile. Only callers publish the returned
candidate after checking the source version and committing its snapshot.
"""
from pi_platform.core.ingest.failures import CandidateIndexingError, EmbeddingDependencyFailure, RefreshInterrupted
from dataclasses import replace
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3

from pi_platform.adapters.ingest.local_pipeline_driver import (
    LocalPipelineDriver, _default_parser_registry, _default_chunker_registry,
)
from pi_platform.core.canonical.value_types import Metadata, Source, KnowledgeState
from pi_platform.core.ingest.runtime_cache import InMemoryRuntimeCache
from pi_platform.core.retrieval.semantic_index_service import ActiveChunk
from pi_platform.core.sync.restore_contract import RestoreRequiresReindex
from pi_platform.ports.ingest.pipeline_driver import CancellationToken
from pi_platform.ports.ingest.source_adapter import SourceContentFamily
from pi_platform.ports.retrieval.hybrid_retrieval import RetrievalHit
from .retrieval_composition import build_production_retrieval_runtime


class _SourceCancellation(CancellationToken):
    def __init__(self, interrupt_event=None):
        self.interrupt_event = interrupt_event
        from threading import Event
        self.event = Event()

    def cancel(self):
        self.event.set()

    def is_cancelled(self):
        return self.event.is_set() or (self.interrupt_event is not None and self.interrupt_event.is_set())


def _parse_source_groups(regular, pdf, *, parallel=True, cancellation=None):
    from concurrent.futures import ThreadPoolExecutor
    token = cancellation if cancellation is not None else _SourceCancellation()

    def run(group):
        try:
            reports = group(token)
        except BaseException:
            token.cancel()
            raise
        if any(report.error_category in {'configuration_error', 'internal_error', 'cancelled'} for report in reports):
            token.cancel()
        return reports

    if not parallel:
        reports = run(regular)
        return reports, () if token.is_cancelled() else run(pdf)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='source-group') as workers:
        pdf_job = workers.submit(run, pdf)
        regular_job = workers.submit(run, regular)
        return regular_job.result(), pdf_job.result()


def _family(path):
    from pi_platform.adapters.python.intelligence import python_family
    p = Path(path)
    if family := python_family(p):
        return family
    if p.suffix.lower() in {'.docx', '.pptx', '.xlsx', '.doc', '.ppt', '.xls'}:
        return SourceContentFamily.OFFICE
    if p.suffix.lower() == '.pdf':
        return SourceContentFamily.PDF
    if p.suffix.lower() in {'.md', '.markdown'}:
        return SourceContentFamily.MARKDOWN
    if p.suffix.lower() in {'.html', '.htm'}:
        return SourceContentFamily.HTML
    if p.suffix.lower() == '.java':
        return SourceContentFamily.JAVA_SOURCE
    if p.name == 'pom.xml':
        return SourceContentFamily.MAVEN_POM
    if p.name in {'build.gradle', 'build.gradle.kts'}:
        return SourceContentFamily.GRADLE_BUILD
    if p.name in {'uv.lock', 'poetry.lock'}:
        return SourceContentFamily.PYTHON_LOCK
    if p.name == 'package.json':
        return SourceContentFamily.NODE_MANIFEST
    if p.name in {'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock'}:
        return SourceContentFamily.NODE_LOCK
    return SourceContentFamily.PLAIN_TEXT


def _load_cache(path):
    cache = InMemoryRuntimeCache()
    if path.is_file():
        saved = json.loads(path.read_text(encoding='utf-8'))
        cache.restore(saved)
    return cache


def _dependency_pin_conflicts(entities):
    """Derive incompatible unconditional exact Python pins from one manifest."""
    import re
    from collections import defaultdict
    from pi_platform.core.canonical.value_types import Evidence, Relation

    declared = defaultdict(dict)
    for entity in entities:
        attrs = entity.metadata.extensions
        path, scope, specifier = entity.metadata.sourcePath, attrs.get('scope'), attrs.get('specifier')
        if (entity.family != 'Dependency' or attrs.get('ecosystem') != 'python'
                or not path or attrs.get('marker') or attrs.get('url')
                or not isinstance(scope, str) or not scope or not isinstance(specifier, str)):
            continue
        pin = re.fullmatch(r'==([0-9]+(?:\.[0-9]+)*)', specifier)
        if pin is None:
            continue
        parts = [part.lstrip('0') or '0' for part in pin[1].split('.')]
        while len(parts) > 1 and parts[-1] == '0':
            parts.pop()
        declared[(path, scope, entity.label)].setdefault(tuple(parts), entity)

    for (_, scope, package), versions in declared.items():
        if len(versions) < 2:
            continue
        ordered = iter(sorted(versions.items()))
        baseline, left = next(ordered)
        for version, right in ordered:
            state = KnowledgeState.CONFLICTING
            evidence = Evidence(state, 'python-exact-pin-conflict/1',
                left.metadata.extensions.get('pi_evidence', {}).get('sourceHash'),
                rationale=f'{package} in {scope} requires both {".".join(baseline)} and {".".join(version)}')
            yield Relation(left.id, right.id, 'CONFLICTS_WITH', evidence=(evidence,), knowledgeState=state)


def _candidate_graph(target, cache_root, cache, *, previous_root=None, progress=None):
    """Snapshot graph bodies into a disposable generation, never canonical Git."""
    from pi_platform.adapters.runtime.sharded_graph import LocalShardedGraph
    from pi_platform.adapters.runtime.graph_expansion import ProductionGraphExpansion, canonical_relation_family
    from pi_platform.core.canonical.value_types import Entity, Relation, from_canonical_json
    def canonical_records():
        for raw in cache.iter_records():
            yield json.loads(raw)
        canonical = target / 'project-knowledge' / 'graph'
        if not canonical.is_dir() or (target / 'project-knowledge/manifests/portable-v2.json').exists():
            return
        for path in sorted(canonical.rglob('*')):
            if not path.is_file() or path.is_symlink() or path.suffix not in {'.json', '.jsonl'}:
                continue
            if 'objects' in path.relative_to(canonical).parts:
                continue
            if path.suffix == '.jsonl':
                with path.open(encoding='utf-8') as handle:
                    for line in handle:
                        if line.strip():
                            yield json.loads(line)
            else:
                body = json.loads(path.read_text(encoding='utf-8'))
                yield from body if isinstance(body, list) else [body]
    # Legacy runtime.db retains historical versions. Only the active canonical
    # tree and current ingestion ownership above define this served graph.
    entities, relations = {}, {}
    for record in canonical_records():
        if not isinstance(record, dict):
            continue
        if {'id', 'family', 'label'}.issubset(record):
            entities[record['id']] = from_canonical_json(Entity, json.dumps(record))
        elif {'sourceId', 'targetId', 'family'}.issubset(record):
            relation = from_canonical_json(Relation, json.dumps(record))
            family = canonical_relation_family(relation.family)
            key = (relation.sourceId, relation.targetId, family)
            if relation.family == family or key not in relations:
                relations[key] = replace(relation, family=family)
    for relation in _dependency_pin_conflicts(entities.values()):
        relations.setdefault((relation.sourceId, relation.targetId, relation.family), relation)
    bodies = [json.dumps(__import__('dataclasses').asdict(v), sort_keys=True) for v in (*entities.values(), *relations.values())]
    generation = hashlib.sha256('\n'.join(sorted(bodies)).encode()).hexdigest()
    graph = LocalShardedGraph(cache_root / 'indexes' / 'graph' / generation)
    from pi_platform.adapters.runtime.candidate_artifacts import build_graph_shards
    build_graph_shards(graph, tuple(entities.values()), tuple(relations.values()),
                       previous_root=previous_root, progress=progress)
    from collections import defaultdict
    by_entity = defaultdict(list)
    by_symbol = defaultdict(list)
    conflicts = []
    stale = []
    for relation in relations.values():
        by_entity[relation.sourceId].append(relation)
        if relation.sourceId != relation.targetId:
            by_entity[relation.targetId].append(relation)
        if relation.family in {'CONFLICTS_WITH', 'CONTRADICTS'} or relation.knowledgeState.value == 'conflicting':
            conflicts.append(relation)
    for entity in entities.values():
        path = entity.metadata.sourcePath
        if path:
            for label in dict.fromkeys((entity.label, entity.metadata.className,
                                        entity.metadata.extensions.get('qualifiedName'))):
                if isinstance(label, str) and label:
                    by_symbol[label].append(entity.id)
        if entity.knowledgeState.value == 'stale':
            stale.append(entity.id)
    return (ProductionGraphExpansion(graph, relations_by_entity=by_entity, entities_by_label=by_symbol), tuple(sorted(entities)),
            tuple(sorted(conflicts, key=lambda edge: (edge.sourceId, edge.targetId, edge.family))), tuple(sorted(stale)))


def _index_dense_generation(runtime, active, *, restore_only=False, cancellation=None):
    """Reuse valid ANN files, otherwise rebuild only from valid SQLite vectors."""
    from pi_platform.adapters.runtime.usearch_dense_index import USearchDenseIndex, compute_source_generation
    from pi_platform.core.retrieval.semantic_index_service import IndexingReport

    dense = runtime.dense_index
    semantic = runtime.semantic_index_service
    if isinstance(dense, USearchDenseIndex) and dense._real_usearch:
        profile_hash = runtime.embedding_profile_hash
        generation = compute_source_generation(
            [chunk.chunk_id for chunk in active],
            retrieval_text_hashes=[chunk.retrieval_text_hash for chunk in active],
            embedding_profile_hash=profile_hash,
        )
        dense.select_generation(generation)
        if (Path(dense.index_path).is_file() and Path(dense.key_sidecar_path).is_file()
                and dense.is_compatible_with(embedding_profile_hash=profile_hash, source_generation=generation)):
            samples = []
            valid_count = 0
            sample_stride = max(1, (len(active) + 63) // 64)
            for start in range(0, len(active), 256):
                batch = active[start:start + 256]
                records = runtime.vector_record_store.get_many([chunk.chunk_id for chunk in batch], profile_hash)
                for chunk in batch:
                    vector = semantic.compatible_cached_vector(chunk, records.get(chunk.chunk_id))
                    if vector is None:
                        break
                    if valid_count % sample_stride == 0:
                        samples.append(vector)
                    valid_count += 1
                if valid_count != start + len(batch):
                    break
            if valid_count == len(active) and dense.load_generation(
                generation, samples=samples,
                metadata={chunk.chunk_id: chunk.metadata for chunk in active},
            ):
                count = len(active)
                return IndexingReport(
                    reused_count=count, embedded_count=0, skipped_count=0,
                    source_generation=generation, expected_vector_count=count,
                    persisted_chunk_ids=tuple(chunk.chunk_id for chunk in active),
                ), True
        dense.reset_candidate(output_dimension=runtime.embedding_model.profile().output_dimension)
    report = semantic.embed_active_chunks(active, allow_embedding=not restore_only, cancellation=cancellation)
    if isinstance(dense, USearchDenseIndex):
        dense.save_generation(report.source_generation)
    return report, False


def index_repository(*, target, cache_root, inventory, previous_inventory, settings, cli_overrides=None,
                     restore_only=False, restore_partial=False, previous_sparse=None, managed_execution=None, interrupt_event=None):
    """Return an unpublished candidate; explicit resumable mode never falls back."""
    import os
    from pi_platform.adapters.runtime.sqlite_ingestion_cache import SqliteIngestionCache, exclusive_indexer
    if restore_partial and not restore_only:
        raise ValueError('Partial import requires restore mode')
    if os.environ.get('PI_REQUIRE_OFFLINE_ASSETS') == '1':
        from pi_platform.deployment.offline_assets import configure
        configure()
    if os.environ.get('PI_PORTABLE_EXPORT', 'off') not in {'off', 'review', 'approved-auto'}:
        raise ValueError('PI_PORTABLE_EXPORT must be off, review or approved-auto')
    engine = os.environ.get('PI_INDEX_ENGINE', 'resumable').strip().lower()
    if engine not in {'legacy', 'resumable'}:
        raise ValueError('PI_INDEX_ENGINE must be legacy or resumable')
    arguments = dict(target=target, cache_root=cache_root, inventory=inventory,
                     previous_inventory=previous_inventory, settings=settings, cli_overrides=cli_overrides,
                     restore_only=restore_only, restore_partial=restore_partial, previous_sparse=previous_sparse,
                     managed_execution=managed_execution, interrupt_event=interrupt_event)
    if restore_only and not (Path(target) / 'project-knowledge/manifests/portable-v2.json').is_file():
        raise RestoreRequiresReindex('No portable snapshot is available')
    from pi_platform.adapters.fs.private_cache import ensure_private_cache
    ensure_private_cache(target, cache_root)
    with exclusive_indexer(cache_root):
        if (Path(cache_root) / 'gc-in-progress.json').exists():
            raise RuntimeError('Interrupted canonical GC; resume scripts/indexing_state.py gc --apply --resume before indexing')
        if (Path(cache_root) / 'restore-in-progress.json').exists():
            raise RuntimeError('Interrupted state restore; complete scripts/indexing_state.py restore --resume before indexing')
        if restore_only and engine == 'legacy':
            raise RestoreRequiresReindex('Restore requires the resumable engine')
        if engine == 'legacy':
            from pi_platform.adapters.sync.portable_format import ROOT
            from pi_platform.adapters.sync.portable_snapshot_reader import verified_snapshot
            root = Path(target) / 'project-knowledge'
            if (root / ROOT).exists():
                with verified_snapshot(root, cache_root):
                    return _index_repository(**arguments)
            return _index_repository(**arguments)
        fingerprint = hashlib.sha256(json.dumps(
            [(e.path, e.content_hash, e.policy) for e in inventory.entries], sort_keys=True).encode()).hexdigest()
        import shutil
        # Conservatively reserve room for candidate canonical data and derived
        # artifacts while retaining the last-good generation. This is a preflight,
        # not a guarantee that later writes cannot exhaust the filesystem.
        source_bytes = 0
        target_root = Path(target).resolve()
        for entry in inventory.entries:
            path = (target_root / entry.path).resolve()
            if not path.is_relative_to(target_root):
                raise ValueError('Inventory source lies outside the target repository')
            try:
                source_bytes += path.stat().st_size
            except OSError:
                pass  # The parser reports missing/unreadable sources precisely.
        from pi_platform.adapters.fs.owned_job_directory import reap_owned_job_directories
        reap_owned_job_directories(Path(cache_root) / 'portable-work', 'portable-')
        reap_owned_job_directories(Path(cache_root) / 'checkpoints', '.export-')
        disk = shutil.disk_usage(cache_root)
        reserve = max(64 * 1024 * 1024, source_bytes * 2, int(disk.total * 0.01))
        if disk.free < reserve:
            raise RuntimeError(f'Insufficient disk space for indexing candidate: need {reserve} bytes free; '
                               f'available {disk.free}. Preserve the active generation and free space.')
        cache = SqliteIngestionCache(Path(cache_root) / 'indexing-state.sqlite', compatibility_hash=fingerprint)
        try:
            cache.import_legacy(Path(cache_root) / 'ingestion.json')
            from contextlib import ExitStack
            from pi_platform.adapters.sync.portable_format import ROOT
            from pi_platform.adapters.sync.portable_import_receipt import PortableImportSession, persist_receipt
            receipt = None
            with ExitStack() as snapshots:
                portable_root = Path(target) / 'project-knowledge'
                from pi_platform.adapters.sync.portable_format import PortableSnapshotError
                plan, rejected = None, False
                try:
                    if (portable_root / ROOT).exists():
                        plan = PortableImportSession(snapshots, portable_root, cache_root,
                            allow_reuse=(not restore_only or restore_partial) and cache.has_published_generation())
                except (PortableSnapshotError, OSError):
                    if restore_only:
                        raise RestoreRequiresReindex('Portable snapshot rejected; reindex required') from None
                    rejected = True
                runtime = _index_repository(**arguments, durable_cache=cache, portable_plan=plan, skip_portable=rejected)
                if plan is not None:
                    receipt = plan.prepare_receipt()
            persist_receipt(cache_root, receipt)
            cache.assert_fence()
            cache.finish('ready')
            return runtime
        except RefreshInterrupted:
            cache.finish('cancelled')
            raise
        except BaseException:
            cache.finish('failed')
            raise
        finally:
            cache.close()


def _index_repository(*, target, cache_root, inventory, previous_inventory, settings, cli_overrides=None,
                      durable_cache=None, portable_plan=None, restore_only=False, restore_partial=False,
                      skip_portable=False, previous_sparse=None, managed_execution=None, interrupt_event=None):
    """Parse current files, reuse vectors and return an unpublished runtime."""
    from pi_platform.adapters.config.runtime_configuration_resolver import RuntimeConfigurationResolver
    target, cache_root = Path(target).resolve(), Path(cache_root).resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    config = RuntimeConfigurationResolver(
        cli_overrides=cli_overrides,
        local_settings_path=target / '.project-intelligence-cache/settings.json',
    ).resolve()
    import os
    if (not restore_only and config.startup_profile == 'production' and config.docling_enabled
            and os.environ.get('PI_PREPARE_DOCLING', '0') == '1'
            and any(_family(e.path) == SourceContentFamily.PDF for e in inventory.entries)):
        from pi_platform.adapters.pdf.real_docling import _pinned_pdf_assets
        _pinned_pdf_assets(do_ocr=True)
    cache_path = cache_root / 'ingestion.json'
    cache = durable_cache if durable_cache is not None else _load_cache(cache_path)
    def progress(stage, total, completed=0, failed=0, degraded=0, state='running'):
        if interrupt_event is not None and interrupt_event.is_set():
            raise RefreshInterrupted()
        if durable_cache is not None:
            durable_cache.stage(stage, total, completed, failed, degraded, state=state)
    active_source_ids = {'repo:' + e.path for e in inventory.entries}
    for sid in cache.source_ids():
        if sid.startswith('repo:') and sid not in active_source_ids:
            cache.invalidate_source(sid, stale=False)
    parsers, chunkers = _default_parser_registry(), _default_chunker_registry()
    image_entries = [e for e in inventory.entries if Path(e.path).suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}]
    image_paths = {e.path for e in image_entries}
    pdf_entries = [e for e in inventory.entries if _family(e.path) == SourceContentFamily.PDF]
    pdf_db = None
    if pdf_entries and config.docling_enabled:
        from pi_platform.adapters.pdf.docling_pdf_adapter import build_real_docling_pdf_adapter
        from pi_platform.adapters.pdf.prescan import PdfPrescanAdapter
        from pi_platform.adapters.runtime.sqlite_ingestion_job_store import SqliteIngestionJobStore
        from pi_platform.adapters.runtime.sqlite_document_graph_store import SqliteDocumentGraphStore
        from pi_platform.adapters.pdf.docling_chunker import PdfStructuralChunker
        pdf_db = sqlite3.connect(cache_root / 'documents-v2.sqlite')
        pdf_db.row_factory = sqlite3.Row
        parsers.register(build_real_docling_pdf_adapter(
            PdfPrescanAdapter(), SqliteIngestionJobStore(pdf_db), SqliteDocumentGraphStore(pdf_db),
            embedding_model_id=settings.model_id, asset_root=cache_root / "document-assets",
        ))
        # Canonical chunks are model-independent. Tokenizer-specific splitting
        # remains a projection at the embedding adapter boundary.
        chunkers.register(PdfStructuralChunker())
    parallel = durable_cache is not None and os.environ.get('PI_INDEX_PARALLEL', '1') == '1'
    from pi_platform.core.ingest.source_decoding_policy import SourceDecodingPolicy, supported_policy_target
    try:
        decoding_policy = SourceDecodingPolicy.load(cache_root)
        # Validate conflicting rules before submitting any parser work.
        for entry in inventory.entries:
            if decoding_policy.profile(entry.path) and not supported_policy_target(entry.path, _family(entry.path)):
                raise ValueError('Legacy decoding rules require a Java or plain-text source')
    except ValueError as exc:
        raise CandidateIndexingError({'configuration_error': 1}) from exc
    driver = LocalPipelineDriver(decoding_policy=decoding_policy, parser_registry=parsers, chunker_registry=chunkers, cache=cache,
                                 parse_workers=None if parallel else 1, parallel_safe_registry=True)
    failures, diagnostics, sources = [], [], []
    require_complete = os.environ.get('PI_INDEX_REQUIRE_COMPLETE', '1') != '0'
    for entry in inventory.entries:
        if entry.path in image_paths:
            continue
        if _family(entry.path) == SourceContentFamily.PDF and not config.docling_enabled:
            cache.invalidate_source('repo:' + entry.path, stale=False)
            continue
        sources.append(Source(
            id='repo:' + entry.path, uri=str(target / entry.path),
            family=_family(entry.path).value, contentHash=entry.content_hash,
            metadata=Metadata(documentId='repo:' + entry.path, version='0.1.0', language='und',
                              sourcePath=entry.path, policy=entry.policy or None,
                              extensions={"portable_identity": "v2"}),
        ))
    from pi_platform.adapters.sync.portable_media import pipeline_key as source_pipeline_key, persist_image, validate_image, IMAGE_PROJECTION
    media_sources = [Source(id='repo:' + e.path, uri=str(target / e.path), family='image', contentHash=e.content_hash,
        metadata=Metadata(documentId='repo:' + e.path, version='0.1.0', language='und', sourcePath=e.path,
                          policy=e.policy or None, extensions={'portable_identity': 'v2', 'media': 'image'}))
        for e in image_entries]
    eligible = len(sources) + len(media_sources)
    portable_import = {'state': 'rejected-snapshot'} if skip_portable else {}
    locally_selected = set()
    if durable_cache is not None:
        from pi_platform.core.canonical.content_address import content_address
        from pi_platform.core.canonical.value_types import to_canonical_json
        selected = [(source.id, source.contentHash,
            content_address(to_canonical_json(source.metadata).decode()), source_pipeline_key(source, driver))
            for source in [*sources, *media_sources]]
        cache.select_sources(selected)
        locally_selected = set(cache.source_ids())
        if portable_plan is not None:
            from pi_platform.adapters.sync.portable_snapshot_importer import import_sources
            if portable_plan.sources_already_present(selected, locally_selected):
                portable_import = portable_plan.reused_source_report(selected)
            else:
                portable_import = import_sources(target, cache_root, cache, [*sources, *media_sources], driver,
                                                 plan=portable_plan.full_plan())
    progress('sources', len(sources) + len(media_sources), len(cache.source_ids()))
    from pi_platform.ports.retrieval.reranker import RerankPolicy
    rerank_policy = RerankPolicy(
        enabled=config.reranking_enabled,
        family=config.reranking_family,
        top_n=config.reranking_top_n,
        timeout_ms=config.reranking_timeout_ms,
    )
    pool_enabled = (not restore_only and durable_cache is not None
                    and bool(os.environ.get('PI_EMBED_POOL_PLAN'))
                    and (cli_overrides or {}).get('embedding_device', 'auto') == 'auto'
                    and (managed_execution or {}).get('backend', os.environ.get('PI_INFERENCE_BACKEND'))
                    == os.environ.get('PI_INFERENCE_BACKEND'))

    def report_pdf_workers(status):
        from pi_platform.core.runtime.runtime_checkpoint import atomic_json
        try:
            atomic_json(cache_root / 'pdf-admission.json', {'job_id': durable_cache.generation, **status})
        except OSError:
            pass  # Status is advisory; it does not own the source transaction.

    def report_document_pool(status):
        from pi_platform.adapters.orchestration.managed_runtime import save_json
        try:
            save_json(cache_root / 'document-pool.json', {
                **status, 'job_id': durable_cache.generation,
            })
        except OSError:
            # A status update is not part of the vector transaction.
            pass

    def build_runtime():
        try:
            return build_production_retrieval_runtime(
                cache_root=cache_root / 'indexes', embedding_alias=config.embedding_model,
                startup_profile=config.startup_profile, device=config.embedding_device,
                model_cache_dir=config.model_cache_dir,
                prefer_real_usearch=config.dense_index == 'usearch',
                rerank_policy=rerank_policy,
                enable_document_pool=pool_enabled,
                on_document_pool_status=report_document_pool if pool_enabled else None,
            )
        except EmbeddingEndpointError as exc:
            raise EmbeddingDependencyFailure(exc, operation='startup-check') from exc

    pending_paths = set()
    pdf_admission = {}
    runtime = warmup = None
    cancellation = _SourceCancellation(interrupt_event)
    pdf_projection = None

    def pdf_projector():
        nonlocal pdf_projection
        if pdf_projection is None:
            from pi_platform.adapters.pdf.runtime_projection import PdfRuntimeProjection
            pdf_projection = PdfRuntimeProjection(runtime.embedding_model.profile().model_id)
        return pdf_projection

    def prewarm_pdf_text(chunk, body):
        # Assets remain on the media lane. Complete text-only projections have
        # the same tokenizer and identity used for the finalized candidate.
        if (body.get('metadata', {}).get('extensions', {}).get('pdf_asset')
                or any(anchor.get('asset_id') for anchor in body.get('anchors', ()) if isinstance(anchor, dict))):
            return None
        return _project_pdf_chunk(chunk, body, pdf_projector(), cache_root, media_enabled=False)[0]

    from contextlib import ExitStack
    from pi_platform.core.retrieval.semantic_index_service import SemanticIndexServiceError
    from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError
    warmup_scope = ExitStack()
    try:
        # Give portable vectors the first chance at their chunk identities.
        # Other complete text projections can warm the managed endpoint.
        if (parallel and not restore_only
                and config.startup_profile == 'production' and config.embedding_model == 'gemma'
                and sources):
            from .document_embedding_warmup import DocumentEmbeddingWarmup
            runtime = build_runtime()
            portable_chunks = (portable_plan.vector_chunk_ids(runtime.embedding_profile_hash)
                               if portable_plan is not None else ())
            warmup = warmup_scope.enter_context(DocumentEmbeddingWarmup(
                cache, runtime.semantic_index_service, cancellation, portable_chunks=portable_chunks,
            ))
        on_report = warmup.accept if warmup is not None else None
        if restore_only:
            restored = set(cache.source_ids())
            pending_paths = {source.metadata.sourcePath for source in (*sources, *media_sources)
                             if source.id not in restored}
            missing = len(pending_paths) + len(inventory.entries) - eligible
            if missing and not restore_partial:
                raise RestoreRequiresReindex('Current source results are missing or incompatible; reindex required',
                    report={**portable_import, 'missingSources': missing})
            reports = ()
        elif (durable_cache is not None and pdf_entries and config.docling_enabled
              and (parallel or os.environ.get('PI_PDF_WORKERS', 'auto') not in ('1', 'auto'))):
            from pi_platform.adapters.pdf.process_sources import pdf_cpu_plan, run_pdf_sources
            if pdf_db is not None:
                pdf_db.commit()
                pdf_db.close()
                pdf_db = None
            regular_sources = [source for source in sources if source.family != 'pdf']
            pdf_sources = [source for source in sources if source.family == 'pdf']
            pool = driver.resource_pool
            concurrent = parallel and bool(regular_sources) and pool.capacity > 1
            cpu_limit = max(1, pool.capacity // 2) if concurrent else pool.capacity
            requested, threads = pdf_cpu_plan(cpu_limit)
            pdf_cpu = min(requested, cpu_limit // threads) * threads
            keys = {source.id: driver.pipeline_key(source) for source in pdf_sources}

            def run_regular(token):
                return driver.run_many(regular_sources, target, cancellation=token, on_report=on_report,
                                       worker_limit=max(1, pool.capacity - pdf_cpu) if concurrent else None)

            def run_pdf(token):
                return run_pdf_sources(pdf_sources, target, cache=cache,
                    documents_db_path=cache_root / 'documents-v2.sqlite', asset_root=cache_root / 'document-assets',
                    embedding_model_id=settings.model_id, pipeline_keys=keys, resource_pool=pool,
                    diagnostics=pdf_admission, cancellation=token, cpu_limit=cpu_limit,
                    on_admission=report_pdf_workers,
                    on_report=(lambda report: warmup.accept(report, project=prewarm_pdf_text)) if warmup else None)

            regular, pdf_reports = _parse_source_groups(run_regular, run_pdf, parallel=concurrent, cancellation=cancellation)
            by_id = {report.source_id: report for report in (*regular, *pdf_reports)}
            reports = tuple(by_id[source.id] for source in sources if source.id in by_id)
        else:
            reports = driver.run_many(sources, target, on_report=on_report, cancellation=cancellation)
        if warmup is not None and not any(
                report.error_category in {'configuration_error', 'internal_error', 'cancelled'} for report in reports):
            warmup.finish()
        source_by_id = {source.id: source for source in sources}
        fatal = Counter()
        for report in reports:
            source = source_by_id[report.source_id]
            if not report.ok:
                cache.invalidate_source(source.id, stale=False)
                failures.append({'path': source.metadata.sourcePath, 'error': report.error_message,
                                 'category': report.error_category})
                failed_stage = next((stage for stage in report.stages if stage.error_category), None)
                diagnostics.append({
                    'path': source.metadata.sourcePath, 'sourceHash': source.contentHash,
                    'family': source.family, 'category': report.error_category,
                    'stage': failed_stage.stage if failed_stage else 'source',
                    'attempts': failed_stage.attempts if failed_stage else 1,
                })
                if report.error_category in {"configuration_error", "internal_error", "cancelled"}:
                    fatal[report.error_category] += 1
        rejected_media = set()
        if not restore_only:
            empty_digest = hashlib.sha256(b'').hexdigest()
            media_supported = config.embedding_model in {'gemma', 'gemma-torch'}
            invalid_images = set()
            if media_supported:
                from concurrent.futures import ThreadPoolExecutor
                pending = [source for source in media_sources
                           if source.contentHash != empty_digest and source.id not in locally_selected]
                if pending:
                    with ThreadPoolExecutor(max_workers=min(4, driver.parse_workers)) as pool:
                        for source, valid in zip(pending, pool.map(validate_image, (source.uri for source in pending))):
                            if not valid:
                                invalid_images.add(source.id)
            for source in media_sources:
                if source.contentHash == empty_digest:
                    category, message = 'invalid_media', 'Image file is empty'
                elif source.id in invalid_images:
                    category, message = 'invalid_media', 'Image data is corrupt or unsupported'
                elif not media_supported:
                    category, message = 'unsupported_modality', 'Image embeddings require the Gemma binding'
                else:
                    continue
                rejected_media.add(source.id)
                cache.invalidate_source(source.id, stale=False)
                failures.append({'path': source.metadata.sourcePath, 'category': category, 'error': message})
                diagnostics.append({'path': source.metadata.sourcePath, 'sourceHash': source.contentHash,
                                    'family': source.family, 'category': category,
                                    'stage': 'source', 'attempts': 1})
        if interrupt_event is not None and interrupt_event.is_set():
            raise RefreshInterrupted()
        if durable_cache is not None and not restore_only:
            from pi_platform.core.ingest.source_failure_report import write_source_failures
            durable_cache.assert_fence()
            write_source_failures(cache_root, job_id=durable_cache.generation,
                                  eligible=eligible, attempted=len(reports) + len(media_sources), failures=diagnostics)
        degraded = sum(report.ok and report.degraded for report in reports)
        if durable_cache is not None and not restore_only and not fatal and len(reports) != len(sources):
            fatal['internal_error'] += 1
        blocked = bool(fatal or (failures and (restore_only or require_complete) and durable_cache is not None))
        if blocked:
            progress('sources', eligible, len(cache.source_ids()), len(failures), degraded, state='failed')
        if fatal:
            raise CandidateIndexingError(dict(fatal))
        if blocked:
            raise CandidateIndexingError(dict(Counter(f['category'] for f in failures)))
    except SemanticIndexServiceError as exc:
        if isinstance(exc.__cause__, EmbeddingEndpointError):
            raise EmbeddingDependencyFailure(exc.__cause__, operation='ingestion') from exc
        raise
    finally:
        warmup_scope.close()
        if pdf_db is not None:
            pdf_db.commit()
            pdf_db.close()
    if durable_cache is not None:
        for source in media_sources:
            if not restore_only and source.id not in rejected_media:
                persist_image(cache, source, driver)
        indexed = len(cache.source_ids())
        if indexed + len(failures) + len(pending_paths) != eligible or (failures and not indexed):
            progress('sources', eligible, indexed, len(failures), degraded, state='failed')
            raise CandidateIndexingError(dict(Counter(f['category'] for f in failures)) or {'internal_error': 1})
    else:
        indexed = eligible - len(failures)
    skipped = len(failures) + len(pending_paths)
    coverage = {'eligible': eligible, 'indexed': indexed, 'skipped': skipped}
    progress('sources', eligible, indexed, skipped, degraded,
             state='complete_with_skips' if skipped else 'complete')
    progress('projection', len(inventory.entries))
    chunks_by_id = {}
    for raw in cache.iter_records():
        data = json.loads(raw)
        body = data.get('chunk', data) if isinstance(data, dict) else {}
        if body.get('rawText') and body.get('id'):
            # Contextual records overwrite their raw counterparts, preserving
            # deterministic retrieval_text produced by the existing pipeline.
            old = chunks_by_id.get(body['id'])
            if old is None or body.get('metadata', {}).get('extensions', {}).get('retrieval_text'):
                chunks_by_id[body['id']] = body
    # Persist the effective retrieval projection per source alongside raw
    # fingerprints. This remains model-independent across vector namespaces.
    projected_entries = []
    for completed, entry in enumerate(inventory.entries, 1):
        source_id = 'repo:' + entry.path
        if durable_cache is not None:
            payloads = cache.source_payloads(source_id)
        else:
            record = cache.source_record(source_id) or {}
            payloads = (cache.get(address) for address in record.get('addresses', ()))
        projected = {}
        for raw in payloads:
            if raw is None:
                continue
            body = json.loads(raw)
            body = body.get('chunk', body) if isinstance(body, dict) else {}
            if body.get('rawText') and body.get('id'):
                text = body.get('metadata', {}).get('extensions', {}).get('retrieval_text') or body.get('contextualText') or body['rawText']
                projected[body['id']] = hashlib.sha256(text.encode()).hexdigest()
        projection_hash = hashlib.sha256(json.dumps(sorted(projected.items())).encode()).hexdigest() if projected else ''
        projected_entries.append(replace(entry, retrieval_text_hash=projection_hash))
        if completed % 256 == 0:
            progress('projection', len(inventory.entries), completed)
    projected_inventory = replace(inventory, entries=tuple(projected_entries))
    catalog, active = {}, []
    for cid, body in sorted(chunks_by_id.items()):
        meta = body.get('metadata', {})
        text = meta.get('extensions', {}).get('retrieval_text') or body.get('contextualText') or body['rawText']
        text_hash = hashlib.sha256(text.encode()).hexdigest()
        metadata = Metadata(**{k: v for k, v in meta.items() if k in Metadata.__dataclass_fields__})
        # Local inbox citations retain their native paths without making
        # persisted chunk identity depend on access policy or engine choice.
        if metadata.policy == 'LOCAL_ONLY' and metadata.sourcePath:
            metadata = replace(metadata, sourcePath=str(target / metadata.sourcePath))
        catalog[cid] = RetrievalHit(
            chunkId=cid, score=0.5, source='sparse', snippet=text,
            contentHash=body.get('contentHash', ''),
            metadata=metadata,
            knowledgeState=KnowledgeState(body.get('provenance', {}).get('knowledgeState', 'verified')), tokenEstimate=max(1, len(text.split())),
        )
        active.append(ActiveChunk(cid, body.get('contentHash', text_hash), text, text_hash, meta))
    # Checked export fragments are search-only evidence. Full local source outputs
    # take precedence; no fragment can satisfy source-cache or restore completeness.
    if portable_plan is not None:
        from pi_platform.adapters.sync.checked_context import context_chunks
        from pi_platform.adapters.sync.safe_export_projector import source_reviews
        for cid, body in context_chunks(portable_plan.contexts(), existing_sources=cache.source_ids(),
                inventory={entry.path: entry for entry in inventory.entries}, reviews=source_reviews(cache_root)):
            text = body['text']; text_hash = body['textHash']
            meta = {'documentId': 'checked-context:' + cid, 'sourcePath': body['path'], 'version':'0.1.0', 'language':'und',
                    'extensions': {'exportProjection': body['projection'], 'originalSourceHash': body['sourceHash']}}
            catalog[cid] = RetrievalHit(chunkId=cid, score=0.5, source='sparse', snippet=text,
                contentHash=text_hash, metadata=Metadata(**meta), knowledgeState=KnowledgeState.VERIFIED,
                tokenEstimate=max(1, len(text.split())))
            active.append(ActiveChunk(cid, text_hash, text, text_hash, meta))
    for entry in image_entries:
        if 'repo:' + entry.path in rejected_media or entry.path in pending_paths:
            continue
        path = (target / entry.path).resolve()
        if not path.is_relative_to(target):
            raise RuntimeError('Image input is outside the target repository')
        cid = hashlib.sha256(('image:' + entry.path).encode()).hexdigest()
        text = 'Image: ' + entry.path
        meta = {'sourcePath': entry.path, 'documentId': 'repo:' + entry.path,
                'version': entry.content_hash, 'language': 'und',
                'policy': entry.policy or None,
                # The media marker lets the reranker know that this
                # candidate was embedded together with its pixels, so a
                # text-only reranker does not demote it for having no
                # textual representation.
                'extensions': {'media': 'image'}}
        image_hash = hashlib.sha256((text + entry.content_hash + IMAGE_PROJECTION).encode()).hexdigest()
        active.append(ActiveChunk(cid, entry.content_hash, text, image_hash, meta, image_path=str(path)))
        catalog[cid] = RetrievalHit(chunkId=cid, score=0.5, source='dense', snippet=text,
            contentHash=entry.content_hash, metadata=Metadata(**meta),
            knowledgeState=KnowledgeState.VERIFIED, tokenEstimate=max(1, len(text.split())))
    def build_search_artifacts():
        from pi_platform.adapters.runtime.bm25_sparse_index import Bm25SparseIndex

        texts = {cid: hit.snippet for cid, hit in catalog.items()}
        exact_rows = [(cid, hashlib.sha256(text.encode()).hexdigest()) for cid, text in texts.items()]
        corpus_hash = hashlib.sha256(json.dumps(exact_rows).encode()).hexdigest()
        exact_path = cache_root / 'indexes' / 'exact' / (corpus_hash + '.sqlite')
        exact_path.parent.mkdir(parents=True, exist_ok=True)
        progress('exact', len(catalog))
        from pi_platform.adapters.runtime.candidate_artifacts import build_exact
        previous_path = cache.published_artifact('exact') if durable_cache is not None else None
        exact = build_exact(exact_path, texts.items(), corpus_hash,
                            previous_path=previous_path,
                            progress=lambda completed, total: progress('exact', total, completed,
                                state='complete' if completed == total else 'running'))
        if durable_cache is not None:
            cache.artifact('exact', 'sqlite-fts', exact_path, corpus_hash, len(catalog))
        progress('graph', 0)
        previous_graph = cache.published_artifact('graph') if durable_cache is not None else None
        graph_expansion, graph_node_ids, conflict_edges, stale_nodes = _candidate_graph(target, cache_root, cache,
            previous_root=previous_graph.parent if previous_graph else None,
            progress=lambda completed, total: progress('graph', total, completed,
                state='complete' if completed == total else 'running'))
        if durable_cache is not None:
            graph_path = graph_expansion._graph.root if hasattr(graph_expansion, '_graph') else None
            if graph_path is not None:
                cache.artifact('graph', 'sharded-graph', graph_path / 'ready.json', graph_path.name, len(graph_node_ids))
        progress('sparse', len(texts))
        base_sparse = previous_sparse if isinstance(previous_sparse, Bm25SparseIndex) else Bm25SparseIndex()
        sparse = base_sparse.with_documents('chunks', texts)
        progress('sparse', len(texts), len(texts), state='complete')
        return exact, graph_expansion, graph_node_ids, sparse, conflict_edges, stale_nodes

    progress('projection', len(inventory.entries), len(inventory.entries), state='complete')
    progress('embedding', len(active))
    if runtime is None:
        runtime = build_runtime()
    pdf_projections = {}
    # A production model must actually load, even for an empty repository.
    if config.startup_profile == 'production':
        from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError, EmbeddingRequest, EmbeddingRole
        if not restore_only:
            try:
                runtime.embedding_model.embed_request(EmbeddingRequest(text='startup health check', role=EmbeddingRole.QUERY))
            except EmbeddingEndpointError as exc:
                raise EmbeddingDependencyFailure(exc, operation='startup-check') from exc
        pdf_chunk_ids = {chunk.chunk_id for chunk in active
                         if str(chunk.metadata.get('sourcePath', '')).lower().endswith('.pdf')}
        if pdf_chunk_ids:
            projection = pdf_projector()
            projected = []
            for chunk in active:
                if chunk.chunk_id not in pdf_chunk_ids:
                    projected.append(chunk)
                    continue
                candidate, identity = _project_pdf_chunk(chunk, chunks_by_id[chunk.chunk_id], projection, cache_root,
                                                         media_enabled=config.embedding_model in {'gemma', 'gemma-torch'})
                pdf_projections[chunk.chunk_id] = identity
                projected.append(candidate)
            active = projected
    if durable_cache is not None:
        runtime.semantic_index_service.set_lane_progress_callback(durable_cache.embedding_lanes)
        runtime.semantic_index_service.set_progress_callback(
            lambda completed, total: progress('embedding', total, completed,
                state='complete' if completed == total else 'running'))
    imported_vectors = 0
    if portable_plan is not None and not portable_plan.vectors_already_present(runtime, active):
        from pi_platform.adapters.sync.portable_snapshot_importer import import_vectors
        imported_vectors = import_vectors(target, cache_root, runtime, active, plan=portable_plan.full_plan())
    pending_vectors = 0
    if restore_partial:
        if not catalog:
            raise RestoreRequiresReindex('No compatible portable text or media available')
        cached = []
        for start in range(0, len(active), 256):
            batch = active[start:start + 256]
            records = runtime.vector_record_store.get_many(
                [chunk.chunk_id for chunk in batch], runtime.embedding_profile_hash)
            cached.extend(chunk for chunk in batch if runtime.semantic_index_service.compatible_cached_vector(
                chunk, records.get(chunk.chunk_id)) is not None)
        pending_vectors = len(active) - len(cached)
        active = cached
    assets_regenerated = 0
    if pdf_projections and not restore_only:
        from pi_platform.adapters.pdf.portable_assets import ensure_local_asset
        from pi_platform.adapters.runtime.sqlite_vector_record_store import decode_vector_payload
        pages = {}
        resolved = []
        for chunk in active:
            descriptor = chunk.metadata.get('extensions', {}).get('pdf_asset')
            record = runtime.vector_record_store.get(chunk.chunk_id, runtime.embedding_profile_hash) if descriptor else None
            exact = (record is not None and record.created_from_retrieval_text_hash == chunk.retrieval_text_hash
                     and record.model_revision == runtime.embedding_model.profile().model_revision
                     and record.dimension == runtime.embedding_model.profile().output_dimension
                     and record.normalization == runtime.embedding_model.profile().normalization)
            if exact:
                try:
                    runtime.semantic_index_service._validate_vector(decode_vector_payload(record.vector_payload), chunk.chunk_id)
                except (ValueError, RuntimeError):
                    exact = False
            if descriptor and config.embedding_model in {'gemma', 'gemma-torch'} and not exact:
                old = len(pages)
                path = ensure_local_asset(target, cache_root, descriptor, pages=pages)
                assets_regenerated += int(len(pages) != old)
                chunk = replace(chunk, image_path=path)
            resolved.append(chunk)
        active = resolved
    from pi_platform.core.retrieval.semantic_index_service import EmbeddingIsolationLimit, SemanticIndexServiceError
    from pi_platform.ports.retrieval.embedding_model import EmbeddingEndpointError
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    artifact_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='search-artifacts') if parallel and driver.parse_workers > 1 else nullcontext()
    try:
        with artifact_worker as worker:
            pending_artifacts = worker.submit(build_search_artifacts) if worker else None
            try:
                from pi_platform.adapters.runtime.sqlite_vector_record_store import SqliteVectorRecordStore
                store = runtime.vector_record_store
                with store.batch_session() if isinstance(store, SqliteVectorRecordStore) else nullcontext():
                    report, dense_generation_loaded = _index_dense_generation(runtime, active, restore_only=restore_only, cancellation=cancellation)
            except BaseException:
                if pending_artifacts is not None:
                    # Wait before mutating candidate inputs or closing its
                    # ingestion cache. Preserve inference failures if both fail.
                    pending_artifacts.cancel()
                raise
        artifacts = pending_artifacts.result() if pending_artifacts is not None else None
    except RestoreRequiresReindex as exc:
        exc.report.update({**portable_import, 'importedVectors': imported_vectors})
        raise
    except SemanticIndexServiceError as exc:
        if isinstance(exc.__cause__, EmbeddingEndpointError):
            raise EmbeddingDependencyFailure(exc.__cause__, operation='index-embedding') from exc
        if isinstance(exc, EmbeddingIsolationLimit):
            raise CandidateIndexingError({'embedding_input_rejected': 1}) from exc
        raise
    embedding_total = len(active)
    if report.rejected_chunk_ids:
        rejected_ids = set(report.rejected_chunk_ids)
        rejected_paths = {chunk.metadata.get('sourcePath') for chunk in active if chunk.chunk_id in rejected_ids}
        known_sources = {source.metadata.sourcePath: source for source in (*sources, *media_sources)}
        already_failed = {failure['path'] for failure in failures}
        newly_failed = (rejected_paths & known_sources.keys()) - already_failed
        failed_sources = [known_sources[path] for path in sorted(newly_failed)]
        failure_counts = Counter()
        for source in failed_sources:
            media = source.family in {'image', 'pdf'}
            category = 'invalid_media' if media else 'embedding_input_rejected'
            failure_counts[category] += 1
            failures.append({'path': source.metadata.sourcePath, 'category': category,
                             'error': 'Embedding runtime rejected an input from this source'})
            diagnostics.append({'path': source.metadata.sourcePath, 'sourceHash': source.contentHash,
                                'family': source.family, 'category': category, 'stage': 'embedding', 'attempts': 1})
            cache.invalidate_source(source.id, stale=False)
        if durable_cache is not None:
            durable_cache.assert_fence()
            write_source_failures(cache_root, job_id=durable_cache.generation, eligible=eligible,
                                  attempted=len(reports) + len(media_sources), failures=diagnostics)
        indexed -= len(failed_sources)
        coverage = {'eligible': eligible, 'indexed': indexed, 'skipped': len(failures)}
        blocked = require_complete or not indexed or rejected_paths - known_sources.keys()
        progress('sources', eligible, indexed, len(failures), state='failed' if blocked else 'complete_with_skips')
        progress('embedding', embedding_total, report.expected_vector_count, len(rejected_ids),
                 state='failed' if blocked else 'complete_with_skips')
        if blocked:
            raise CandidateIndexingError(dict(failure_counts) or {'embedding_input_rejected': 1})
        retained = set(report.persisted_chunk_ids)
        active = [chunk for chunk in active if chunk.chunk_id in retained]
        catalog = {cid: hit for cid, hit in catalog.items() if cid in retained}
        pdf_projections = {cid: value for cid, value in pdf_projections.items() if cid in retained}
        artifacts = None  # The final selection excludes the rejected sources.
    exact, graph_expansion, graph_node_ids, sparse, conflict_edges, stale_nodes = artifacts if artifacts is not None else build_search_artifacts()
    from pi_platform.core.orchestration.retrieval_composition import build_hybrid_retrieval, build_multi_stage_retrieval
    hybrid = build_hybrid_retrieval(dense_index=runtime.dense_index, sparse_index=sparse,
                                    exact_lookup=exact, embedding_model=runtime.embedding_model if active or not restore_partial else None,
                                    chunk_catalog=catalog, lexical_fallback=restore_partial)
    multi = build_multi_stage_retrieval(hybrid_retrieval=hybrid, metadata_filter=runtime.metadata_filter,
                graph_expansion=graph_expansion, reranker=runtime.reranker,
                context_assembler=runtime.context_assembler, rerank_policy=rerank_policy)
    runtime = replace(runtime, exact_lookup=exact, graph_expansion=graph_expansion, sparse_index=sparse,
                      hybrid_retrieval=hybrid, multi_stage_retrieval=multi)
    if durable_cache is not None:
        from pi_platform.adapters.sync.portable_pdf_vectors import persist_projections
        persist_projections(cache_root, runtime.embedding_profile_hash, pdf_projections)
    if not report.rejected_chunk_ids:
        progress('embedding', len(active), len(active), state='complete')
    if durable_cache is not None and hasattr(runtime.dense_index, 'index_path'):
        index_path = Path(runtime.dense_index.index_path)
        for path in (index_path, index_path.with_suffix('.meta.json'), Path(str(index_path) + '.keys.json')):
            if path.is_file():
                cache.artifact(path.name, 'dense', path, report.source_generation, len(active))
    if durable_cache is None:
        saved = {**cache.snapshot(), 'failures': failures}
        from pi_platform.adapters.runtime.candidate_artifacts import atomic_bytes
        atomic_bytes(cache_path, json.dumps(saved, sort_keys=True).encode())
    from pi_platform.core.wiki.llm_wiki import INDEX_FILENAME, LOG_FILENAME
    wiki_prefix = 'project-knowledge/wiki/'
    failed_sources = {failure['path'] for failure in failures}
    indexed_wiki_pages = sum(
        entry.path.startswith(wiki_prefix) and entry.path.endswith('.md')
        and entry.path.removeprefix(wiki_prefix) not in {INDEX_FILENAME, LOG_FILENAME}
        and entry.path not in failed_sources and entry.path not in pending_paths
        for entry in projected_inventory.entries
    )
    if restore_partial and (pending_paths or pending_vectors):
        progress('portable-catchup', len(pending_paths) + pending_vectors, state='complete_with_skips')
    return replace(runtime, extra={
        'portable_import': {**portable_import, 'importedVectors': imported_vectors},
        'figure_assets_regenerated': assets_regenerated,
        'source_inventory': projected_inventory,
        'graph_node_ids': graph_node_ids,
        'conflicting_relations': conflict_edges,
        'stale_graph_ids': stale_nodes,
        'stale_chunk_ids': tuple(cid for cid, hit in catalog.items() if hit.knowledgeState is KnowledgeState.STALE),
        'conflicting_chunks': tuple(hit for hit in catalog.values() if hit.knowledgeState is KnowledgeState.CONFLICTING),
        'chunk_ids': tuple(catalog), 'chunk_catalog': catalog,
        'source_generation': report.source_generation,
        'dense_generation_loaded': dense_generation_loaded,
        'indexing_report': report, 'source_failures': failures, 'source_coverage': coverage,
        'indexed_wiki_pages': indexed_wiki_pages,
        'portable_catchup': {'pending_sources': len(pending_paths), 'pending_vectors': pending_vectors}
                           if restore_partial and (pending_paths or pending_vectors) else None,
        'pending_source_paths': frozenset(pending_paths),
        'resolved_configuration': config.as_dict(),
        'index_engine': 'resumable' if durable_cache is not None else 'legacy',
        'index_job_id': durable_cache.generation if durable_cache is not None else '',
        'index_fence': durable_cache.fence if durable_cache is not None else 0,
        'source_parse_hits': sum(any(stage.stage == 'parse' and stage.cache_hit for stage in report.stages) for report in reports),
        'source_parse_misses': sum(any(stage.stage == 'parse' and not stage.cache_hit for stage in report.stages) for report in reports),
        'source_admission': driver.last_admission,
        'pdf_admission': pdf_admission,
        'prewarmed_vectors': warmup.persisted if warmup is not None else 0,
    })


def _project_pdf_chunk(chunk, body, projector, cache_root, *, media_enabled):
    from pi_platform.adapters.pdf.runtime_projection import PDF_RUNTIME_PROJECTION_VERSION
    from pi_platform.adapters.sync.portable_pdf_vectors import projection_hash

    descriptor = body.get('metadata', {}).get('extensions', {}).get('pdf_asset')
    image_path = _figure_image_path(body, cache_root) if media_enabled and descriptor is None else None
    segments = projector(body)
    if not segments:
        raise RuntimeError(f"PDF projection produced no text for {chunk.chunk_id}")
    image_hash = None
    if media_enabled and descriptor:
        image_hash = descriptor['byteHash']
    elif image_path:
        image_hash = hashlib.sha256(Path(image_path).read_bytes()).hexdigest()
    identity = {'version': PDF_RUNTIME_PROJECTION_VERSION, 'aggregation': 'normalized-mean/v1',
                'max_tokens': 512, 'canonical_text_hash': chunk.retrieval_text_hash,
                'segments': segments, 'image_hash': image_hash}
    return replace(chunk, embedding_segments=segments, image_path=image_path,
                   retrieval_text_hash=projection_hash(identity)), identity


def _figure_image_path(body, cache_root):
    """Resolve only verified, extracted local PDF image assets for Gemma."""
    from pi_platform.adapters.runtime.sqlite_document_graph_store import SqliteDocumentGraphStore
    asset_ids = [a.get('asset_id') for a in body.get('anchors', ()) if isinstance(a, dict) and a.get('asset_id')]
    if not asset_ids:
        return None
    from contextlib import closing
    with closing(sqlite3.connect(cache_root / 'documents-v2.sqlite')) as db:
        db.row_factory = sqlite3.Row
        asset = SqliteDocumentGraphStore(db).get_asset(asset_ids[0])
    if asset is None:
        raise RuntimeError('PDF figure asset missing from document store')
    path = Path(asset.cas_path).resolve()
    if not path.is_relative_to((cache_root / 'document-assets').resolve()) or not path.is_file():
        raise RuntimeError('PDF figure asset is missing or outside the document asset cache')
    if hashlib.sha256(path.read_bytes()).hexdigest() != asset.byte_hash:
        raise RuntimeError('PDF figure asset checksum mismatch')
    return str(path)
