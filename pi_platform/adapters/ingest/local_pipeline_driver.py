"""Default ``PipelineDriverPort`` implementation.

Implements the §18 ingestion pipeline coordinator: the ordered
five-stage sequence parse -> chunk -> enrich -> emit -> store, the
per-stage error-handling contract (transient no-op in Phase 2,
permanent aborts the source, configuration_error aborts the
pipeline, cancelled flushes and stops), per-chunk SHA-256 content
addressing through the runtime cache, and the ``PipelineReport``
instrumentation returned to the caller.
"""

from __future__ import annotations

from pi_platform.core.sync.export_policy import diagnostic_source, sensitive_text

from pi_platform.adapters.python.intelligence import PythonManifestAdapter, PythonSourceAdapter, PythonWheelAdapter
from pi_platform.adapters.research.lock_ingest import (
    NodeLockAdapter,
    NodeManifestAdapter,
    PythonLockAdapter,
)

import time
from pathlib import Path
from typing import List, Optional, Sequence

from pi_platform.adapters.fs.local_source_adapter import LocalSourceAdapter
from pi_platform.adapters.html.html_adapter import HtmlAdapter
from pi_platform.adapters.office.office_adapter import OfficeAdapter
from pi_platform.adapters.ingest.chunkers import (
    HtmlChunker,
    MarkdownChunker,
    PlainTextChunker,
)
from pi_platform.adapters.ingest.layered_context_enricher import (
    LayeredContextEnricher,
)
from pi_platform.adapters.java.gradle_adapter import GradleAdapter
from pi_platform.adapters.java.jar_adapter import JarAdapter
from pi_platform.adapters.java.java_structured_adapter import (
    JavaStructuredAdapter,
    JavaStructuredChunker,
)
from pi_platform.adapters.java.maven_adapter import MavenAdapter
from pi_platform.adapters.markdown.markdown_adapter import MarkdownAdapter
from pi_platform.adapters.openspec.openspec_change_adapter import (
    OpenSpecChangeAdapter,
    OpenSpecChunker,
)

from pi_platform.core.canonical.content_address import content_address_bytes
from pi_platform.core.canonical.value_types import (
    ContextualChunk,
    KnowledgeState,
    Source,
    to_canonical_json,
)
from pi_platform.core.ingest.runtime_cache import InMemoryRuntimeCache

from pi_platform.ports.ingest.chunker import ChunkerError, ChunkerRegistry
from pi_platform.ports.ingest.context_enricher import (
    ContextEnricherPort,
)
from pi_platform.ports.ingest.pipeline_driver import (
    CancellationToken,
    PipelineDriverPort,
    PipelineReport,
    StageError,
    StageErrorCategory,
    StageOutcome,
)
from pi_platform.ports.ingest.source_adapter import (
    AdapterMissing,
    SourceAdapterError,
    SourceReadError,
    SourceAdapterRegistry,
    SourceContentFamily,
)


__all__ = [
    "LocalPipelineDriver",
    "ContextEnricherRegistry",
]


STAGE_PARSE = "parse"
STAGE_CHUNK = "chunk"
STAGE_ENRICH = "enrich"
STAGE_EMIT = "emit"
STAGE_STORE = "store"

STAGE_SEQUENCE = (
    STAGE_PARSE,
    STAGE_CHUNK,
    STAGE_ENRICH,
    STAGE_EMIT,
    STAGE_STORE,
)


class ContextEnricherRegistry:
    """Simple dict wrapper mapping content families to enrichers."""

    DEFAULT_FAMILIES: Sequence[SourceContentFamily] = (
        SourceContentFamily.MARKDOWN,
        SourceContentFamily.HTML,
        SourceContentFamily.PLAIN_TEXT,
        SourceContentFamily.JAVA_SOURCE,
        SourceContentFamily.JAR,
        SourceContentFamily.MAVEN_POM,
        SourceContentFamily.GRADLE_BUILD,
        SourceContentFamily.OPENSPEC,
    )

    def __init__(
        self, enrichers: Optional[Sequence[ContextEnricherPort]] = None
    ) -> None:
        self._enrichers: dict[SourceContentFamily, ContextEnricherPort] = {}
        if enrichers is None:
            enrichers = [
                LayeredContextEnricher(family=family)
                for family in self.DEFAULT_FAMILIES
            ]
        for enricher in enrichers:
            self.register(enricher)

    def register(self, enricher: ContextEnricherPort) -> None:
        self._enrichers[enricher.family] = enricher

    def resolve(self, family: SourceContentFamily) -> ContextEnricherPort:
        enricher = self._enrichers.get(family)
        if enricher is not None:
            return enricher
        fallback = self._enrichers.get(SourceContentFamily.PLAIN_TEXT)
        if fallback is not None:
            return fallback
        return LayeredContextEnricher()


def _default_parser_registry() -> SourceAdapterRegistry:
    registry = SourceAdapterRegistry()
    for adapter in (
        MarkdownAdapter(),
        HtmlAdapter(),
        OfficeAdapter(),
        LocalSourceAdapter(),
        JavaStructuredAdapter(),
        JarAdapter(),
        PythonManifestAdapter(),
        PythonSourceAdapter(),
        PythonWheelAdapter(),
        NodeManifestAdapter(),
        NodeLockAdapter(),
        PythonLockAdapter(),
        MavenAdapter(),
        GradleAdapter(),
        OpenSpecChangeAdapter(),
    ):
        registry.register(adapter)
    return registry


def _default_chunker_registry() -> ChunkerRegistry:
    registry = ChunkerRegistry()
    for chunker in (
        MarkdownChunker(),
        HtmlChunker(),
        PlainTextChunker(),
        JavaStructuredChunker(),
        OpenSpecChunker(),
        *[
            DependencyChunker(f)
            for f in (
                SourceContentFamily.OFFICE,
                SourceContentFamily.JAR,
                SourceContentFamily.PYTHON_SOURCE,
                SourceContentFamily.PYTHON_MANIFEST,
                SourceContentFamily.PYTHON_WHEEL,
                SourceContentFamily.MAVEN_POM,
                SourceContentFamily.GRADLE_BUILD,
                SourceContentFamily.PYTHON_LOCK,
                SourceContentFamily.NODE_MANIFEST,
                SourceContentFamily.NODE_LOCK,
            )
        ],
    ):
        registry.register(chunker)
    return registry


class DependencyChunker(PlainTextChunker):
    def __init__(self, family):
        self.family = family


class LocalPipelineDriver(PipelineDriverPort):
    """Five stages with cached completion, bounded retry and runtime record emission."""

    def __init__(
        self,
        *,
        parser_registry=None,
        chunker_registry=None,
        enricher_registry=None,
        cache=None,
        project_version=None,
        chunker_context=None,
        enricher_context=None,
        retry_delay=0.01,
        parse_workers=None,
        resource_pool=None,
        parallel_safe_registry=False,
        memory_probe=None,
        worker_peak_estimator=None,
        memory_target_percent=50,
        decoding_policy=None,
        decoding_root=None,
    ):
        self._parsers = (
            parser_registry
            if parser_registry is not None
            else _default_parser_registry()
        )
        self._chunkers = (
            chunker_registry
            if chunker_registry is not None
            else _default_chunker_registry()
        )
        self._enrichers = (
            enricher_registry
            if enricher_registry is not None
            else ContextEnricherRegistry()
        )
        self._cache = cache if cache is not None else InMemoryRuntimeCache()
        self.project_version = project_version
        self.chunker_context = chunker_context
        self.enricher_context = enricher_context
        self.retry_delay = retry_delay
        self.decoding_policy = decoding_policy
        self.decoding_root = Path(decoding_root).resolve() if decoding_root is not None else None
        from pi_platform.adapters.runtime.host_resources import parse_worker_budget
        from pi_platform.core.orchestration.resource_budget import ResourceTokenPool
        self.parse_workers = parse_worker_budget(parse_workers)
        self.resource_pool = resource_pool or ResourceTokenPool(self.parse_workers)
        self._parallel_safe = (
            parser_registry is None and chunker_registry is None and enricher_registry is None
        ) or parallel_safe_registry
        # Optional model adapters may carry session state; they require their own
        # worker factory before sharing an enricher context across sources.
        if self.enricher_context is not None and (
            getattr(self.enricher_context, "enable_optional_llm", False)
            or getattr(self.enricher_context, "local_contextualizer", None) is not None
            or (getattr(self.enricher_context, "extra", {}) or {}).get("local_llm") is not None
        ):
            self._parallel_safe = False
        if not 0 < memory_target_percent <= 100:
            raise ValueError("memory target must be in (0, 100]")
        from pi_platform.adapters.runtime.host_resources import probe_available_memory, estimate_source_worker_peak
        self.memory_probe = memory_probe or probe_available_memory
        self.worker_peak_estimator = worker_peak_estimator or estimate_source_worker_peak
        self.memory_target_percent = memory_target_percent
        self.last_admission = {}

    def _resolve_chunker(self, family, chunk_ctx):
        """Return the structural chunker, token-budget-wrapped when needed.

        Change Package B3 wiring: when the active ``ChunkerContext``
        carries token fields (``target_tokens`` / ``max_tokens``) the
        structural chunker is wrapped with a
        :class:`TokenBudgetNormalizer` so oversized pieces are split and
        compatible peers merged. With no token fields set the legacy
        byte-based chunker is returned untouched.
        """
        structural = self._chunkers.resolve(family)
        has_token_fields = (
            getattr(chunk_ctx, "target_tokens", None) is not None
            or getattr(chunk_ctx, "max_tokens", None) is not None
        )
        if not has_token_fields:
            return structural
        try:
            from pi_platform.adapters.ingest.tokenizers import HashingTokenizer
            from pi_platform.core.ingest.token_budget import TokenBudgetNormalizer

            max_chunk_bytes = (
                chunk_ctx.max_chunk_bytes
                if getattr(chunk_ctx, "max_chunk_bytes", 0) > 0
                else 16384
            )
            normalizer = TokenBudgetNormalizer(
                HashingTokenizer(),
                max_chunk_bytes=max_chunk_bytes,
            )
            return normalizer.wrap(structural)
        except Exception:
            return structural

    def _apply_retrieval_text(self, contextual_chunks, enrich_ctx):
        """Build ``retrieval_text`` for each enriched chunk (B4 wiring).

        Uses :class:`DeterministicRetrievalTextBuilder` by default. When
        a :class:`LocalContextualizer` is wired on the enricher context
        and its inference policy allows local models, the opt-in
        :class:`LocalContextualizerRetrievalTextBuilder` is used so the
        contextualizer summary is appended as an explicit ``inferred:``
        part. The built text and its content hash are stored under
        ``chunk.metadata.extensions``; ``contextualText`` mirrors the
        retrieval text when one was produced.
        """
        import dataclasses

        from pi_platform.core.ingest.retrieval_text_builder import (
            DeterministicRetrievalTextBuilder,
            LocalContextualizerRetrievalTextBuilder,
        )

        local_contextualizer = getattr(enrich_ctx, "local_contextualizer", None)
        use_local = False
        if local_contextualizer is not None:
            try:
                from pi_platform.ports.ingest.inference_policy import (
                    policy_allows,
                )

                use_local = policy_allows(
                    local_contextualizer.policy, model_kind="local",
                )
            except Exception:
                use_local = False
        builder = (
            LocalContextualizerRetrievalTextBuilder()
            if use_local
            else DeterministicRetrievalTextBuilder()
        )
        document = getattr(enrich_ctx, "document", None) or None
        output = []
        for contextual in contextual_chunks:
            chunk = contextual.chunk
            local_enrichment = None
            if use_local:
                assumption = (chunk.metadata.extensions or {}).get(
                    "pi_assumption",
                ) or {}
                summary_text = assumption.get("context_summary") or ""
                if summary_text:
                    from types import SimpleNamespace

                    local_enrichment = SimpleNamespace(
                        context_summary=summary_text,
                    )
            try:
                retrieval = builder.build(
                    chunk=chunk,
                    document=document,
                    section=None,
                    metadata=chunk.metadata,
                    local_enrichment=local_enrichment,
                )
            except Exception:
                output.append(contextual)
                continue
            extensions = dict(chunk.metadata.extensions or {})
            extensions["retrieval_text"] = retrieval.text
            extensions["retrieval_text_hash"] = retrieval.content_hash
            new_chunk = dataclasses.replace(
                chunk,
                metadata=dataclasses.replace(chunk.metadata, extensions=extensions),
            )
            if retrieval.text:
                new_chunk = dataclasses.replace(
                    new_chunk, contextualText=retrieval.text,
                )
            output.append(dataclasses.replace(contextual, chunk=new_chunk))
        return tuple(output)

    def pipeline_key(self, source):
        """Return the source/configuration compatibility key without cache access."""
        from pi_platform.core.canonical.content_address import content_address
        from pi_platform.core.canonical.value_types import dataclass_to_dict
        portable = source.metadata.extensions.get("portable_identity") == "v2"
        from pi_platform.core.ingest.retrieval_text_builder import DeterministicRetrievalTextBuilder
        components = None
        relative = (Path(source.uri).resolve().relative_to(self.decoding_root).as_posix()
                    if self.decoding_root is not None else source.metadata.sourcePath or source.id.removeprefix('repo:'))
        profile = self.decoding_policy.profile(relative) if self.decoding_policy is not None else None
        from pi_platform.core.ingest.source_decoding_policy import AUTOMATIC_DECODING_REVISION, AUTOMATIC_TEXT_FAMILIES
        decoding_identity = ('source-decoding/v1:' + profile if profile else
                             AUTOMATIC_DECODING_REVISION if source.family in AUTOMATIC_TEXT_FAMILIES else None)
        if portable:
            family = SourceContentFamily(source.family)
            parser, chunker, enricher = (self._parsers.resolve(family),
                self._chunkers.resolve(family), self._enrichers.resolve(family))
            components = {
                "schema": "portable/v2", "pipeline": "phase2-portable-1",
                "parser": type(parser).__module__ + "." + type(parser).__name__,
                "parserStrategy": getattr(parser, "_strategy_version", None),
                "chunker": type(chunker).__module__ + "." + type(chunker).__name__,
                "enricher": type(enricher).__module__ + "." + type(enricher).__name__,
                "retrievalText": DeterministicRetrievalTextBuilder.strategy_version,
                **({'pdfAssets': 'pdf-figure/1'} if family == SourceContentFamily.PDF else {}),
            }
        return content_address(
            {
                **({"portableComponents": components} if portable else {}),
                "source": source.contentHash,
                "uri": (source.id if source.metadata.extensions.get("portable_identity") == "v2" else source.uri),
                "metadata": dataclass_to_dict(source.metadata),
                "pipelineVersion": "phase2-2",
                **({"sourceDecoding": decoding_identity} if decoding_identity else {}),
                "chunking": (
                    dataclass_to_dict(self.chunker_context)
                    if self.chunker_context
                    else None
                ),
                "enrichment": (
                    dataclass_to_dict(self.enricher_context)
                    if self.enricher_context
                    else None
                ),
                "parsers": [
                    (
                        f.value,
                        type(self._parsers.resolve(f)).__name__,
                        getattr(
                            getattr(self._parsers.resolve(f), "parser", None),
                            "parser_version",
                            None,
                        ),
                    )
                    for f in self._parsers.families()
                ],
            }
        )

    def run(self, source, project_root, *, cancellation=None, cache=None):
        import json
        import logging
        import dataclasses
        from datetime import datetime, timezone
        from pi_platform.core.canonical.content_address import (
            content_address,
            chunk_content_address,
        )
        from pi_platform.ports.ingest.source_adapter import SourceAdapterContext
        from pi_platform.ports.ingest.java_parser import (
            JavaParserMissing,
            JavaParserVersionMismatch,
            JavaParserTimeout,
            JavaParserCorruptOutput,
        )

        log = logging.getLogger(__name__)
        log_source_id = diagnostic_source(source)
        active = cache if cache is not None else self._cache
        if hasattr(active, "source_buffer"):
            active = active.source_buffer(source.id)
        started_at = datetime.now(timezone.utc).isoformat()
        stages, chunks, enriched, addresses = [], (), (), []
        parsed = None
        hits = misses = 0
        stage = STAGE_PARSE
        state = {
            "LOCAL_ONLY": KnowledgeState.UNKNOWN,
            "REFERENCE": KnowledgeState.ASSUMPTION,
        }.get(source.metadata.policy, KnowledgeState.VERIFIED)
        key = self.pipeline_key(source)

        def report(category=None, message=None):
            return PipelineReport(
                source.id,
                source.contentHash,
                tuple(stages),
                len(chunks),
                len(parsed.entities) if parsed else 0,
                len(parsed.relations) if parsed else 0,
                len(parsed.evidence) if parsed else 0,
                hits,
                misses,
                state if category is None else KnowledgeState.UNKNOWN,
                category,
                message,
                self.project_version,
                (source,),
                started_at,
                datetime.now(timezone.utc).isoformat(),
                degraded=bool(parsed and parsed.knowledge_state is not KnowledgeState.VERIFIED),
            )

        def flush():
            for chunk in chunks:
                raw = to_canonical_json(chunk)
                k = content_address_bytes(raw) if getattr(active, "immutable_payloads", False) else chunk_content_address(chunk)
                active.put(k, raw)
                addresses.append(k)

        def checkpoint_cancel():
            if cancellation is not None and cancellation.is_cancelled():
                flush()
                raise StageError(
                    StageErrorCategory.CANCELLED,
                    "pipeline cancelled; partial chunks flushed",
                )

        def verify_portable_source_bytes():
            if source.metadata.extensions.get("portable_identity") != "v2":
                return
            from pi_platform.adapters.runtime.sqlite_ingestion_cache import _file_checksum, IndexingStateError
            try:
                unchanged = _file_checksum(Path(source.uri)) == source.contentHash
            except IndexingStateError as exc:
                raise StageError(StageErrorCategory.CANCELLED, "Source unavailable during parsing; result not cached") from exc
            if not unchanged:
                raise StageError(StageErrorCategory.CANCELLED, "Source bytes changed during parsing; result not cached")

        def operation(name, function):
            nonlocal stage
            stage = name
            checkpoint_cancel()
            started = time.perf_counter()
            for attempt in range(1, 5):
                try:
                    result = function()
                    stages.append(
                        StageOutcome(
                            name,
                            False,
                            len(result) if isinstance(result, (tuple, list)) else 1,
                            (time.perf_counter() - started) * 1000,
                            source_id=source.id,
                            attempts=attempt,
                        )
                    )
                    log.info(
                        "stage=%s source=%s attempt=%s outcome=ok",
                        name,
                        log_source_id,
                        attempt,
                    )
                    return result
                except (JavaParserTimeout, StageError) as exc:
                    category = (
                        StageErrorCategory.TRANSIENT
                        if isinstance(exc, JavaParserTimeout)
                        else exc.category
                    )
                    log.warning(
                        "stage=%s source=%s attempt=%s category=%s",
                        name,
                        log_source_id,
                        attempt,
                        category.value,
                    )
                    if category is not StageErrorCategory.TRANSIENT or attempt == 4:
                        raise StageError(category, str(exc)) from exc
                    checkpoint_cancel()
                    time.sleep(min(self.retry_delay * 2 ** (attempt - 1), 1.0))

        try:
            for registered_family in self._parsers.families():
                registered_parser = getattr(
                    self._parsers.resolve(registered_family), "parser", None
                )
                if (
                    registered_parser is not None
                    and getattr(registered_parser, "required", False)
                    and not registered_parser.is_available()
                ):
                    raise JavaParserMissing(
                        "required Java parser unavailable; no sources processed"
                    )
            family = SourceContentFamily(source.family)
            self._parsers.resolve(family)
            self._chunkers.resolve(family)
            checkpoint_cancel()
            previous = (
                active.source_record(source.id)
                if hasattr(active, "source_record")
                else None
            )
            if previous and (
                previous["hash"] != source.contentHash or previous["key"] != key
            ):
                active.invalidate_source(source.id, stale=False)
            cached = active.get(key)
            if cached is not None:
                data = json.loads(cached)
                hits = data["chunkCount"]
                state = KnowledgeState(data["knowledgeState"])
                stages = [
                    StageOutcome(
                        name,
                        True,
                        data.get("chunkCount", 0),
                        0,
                        source_id=source.id,
                        outcome="skipped",
                        content_addresses=tuple(data["addresses"]),
                    )
                    for name in STAGE_SEQUENCE
                ]
                return dataclasses.replace(
                    report(),
                    chunk_count=data["chunkCount"],
                    entity_count=data["entityCount"],
                    relation_count=data["relationCount"],
                    evidence_count=data["evidenceCount"],
                    degraded=bool(data.get("degraded", False)),
                )
            verify_portable_source_bytes()
            adapter = self._parsers.resolve(family)
            parsed = operation(
                STAGE_PARSE,
                lambda: adapter.parse(
                    source,
                    SourceAdapterContext(
                        Path(project_root),
                        project_version=self.project_version,
                        cancellation=cancellation,
                        metadata_overrides={"decoding_policy": self.decoding_policy},
                    ),
                ),
            )
            if parsed.knowledge_state is not KnowledgeState.VERIFIED:
                state = parsed.knowledge_state
            from pi_platform.ports.ingest.chunker import ChunkerContext
            from pi_platform.ports.ingest.context_enricher import EnricherContext

            chunk_ctx = dataclasses.replace(
                self.chunker_context or ChunkerContext(),
                source_hash=source.contentHash,
                cancellation=cancellation,
            )
            enrich_ctx = dataclasses.replace(
                self.enricher_context or EnricherContext(),
                document=parsed.document,
                source=source,
                project_version=self.project_version,
                cancellation=cancellation,
            )
            active_chunker = self._resolve_chunker(family, chunk_ctx)
            chunks = operation(
                STAGE_CHUNK,
                lambda: active_chunker.chunk(
                    parsed.document, parsed.sections, chunk_ctx
                ),
            )
            if state is not KnowledgeState.VERIFIED:
                chunks = tuple(
                    dataclasses.replace(
                        c,
                        provenance=dataclasses.replace(
                            c.provenance, knowledgeState=state, rationale=(source.metadata.sourcePath
                                if source.metadata.extensions.get("portable_identity") == "v2" else source.uri)
                        ),
                    )
                    for c in chunks
                )

            def enrich():
                nonlocal hits, misses
                output = []
                for c in chunks:
                    checkpoint_cancel()
                    body_key = chunk_content_address(c)
                    if active.get(body_key) is not None:
                        hits += 1
                    else:
                        misses += 1
                    # Body reuse never suppresses source-derived metadata/provenance updates.
                    contextual, _ = self._enrichers.resolve(family).enrich(
                        (c,), enrich_ctx
                    )
                    output.extend(self._apply_retrieval_text(contextual, enrich_ctx))
                return tuple(output)

            enriched = operation(STAGE_ENRICH, enrich)
            records = operation(
                STAGE_EMIT,
                lambda: (*parsed.entities, *parsed.relations, *parsed.evidence),
            )

            def store():
                for c in chunks:
                    raw = to_canonical_json(c)
                    k = content_address_bytes(raw) if getattr(active, "immutable_payloads", False) else chunk_content_address(c)
                    active.put(k, raw)
                    addresses.append(k)
                if source.metadata.extensions.get("portable_identity") == "v2":
                    # Portable parent/section identities must not point only to
                    # parser-private documents that disappear on a cold clone.
                    from pi_platform.core.canonical.value_types import dataclass_to_dict
                    from pi_platform.core.canonical.serializer import canonical_dump_json
                    structures = [{"kind": "document", "id": parsed.document.id,
                        "title": parsed.document.title,
                        "metadata": dataclass_to_dict(parsed.document.metadata),
                        "sectionIds": [section.id for section in parsed.sections]}]
                    structures.extend({"kind": "section", "id": section.id,
                        "heading": section.heading, "level": section.level,
                        "parentId": section.parentId, "documentId": parsed.document.id,
                        "chunkIds": [c.id for c in chunks if c.parentId == section.id]}
                        for section in parsed.sections)
                    for structure in structures:
                        raw = canonical_dump_json(structure)
                        address = content_address_bytes(raw)
                        active.put(address, raw)
                        addresses.append(address)
                for record in (*enriched, *records):
                    raw = to_canonical_json(record)
                    k = content_address_bytes(raw)
                    active.put(k, raw)
                    addresses.append(k)
                return tuple(addresses)

            operation(STAGE_STORE, store)
            for i, outcome in enumerate(stages):
                stages[i] = dataclasses.replace(
                    outcome, content_addresses=tuple(addresses)
                )
            data = {
                "chunkCount": len(chunks),
                "entityCount": len(parsed.entities),
                "relationCount": len(parsed.relations),
                "evidenceCount": len(parsed.evidence),
                "knowledgeState": state.value,
                "degraded": parsed.knowledge_state is not KnowledgeState.VERIFIED,
                "addresses": addresses,
            }
            checkpoint_cancel()
            verify_portable_source_bytes()
            active.put(key, json.dumps(data, sort_keys=True).encode())
            if hasattr(active, "complete_source"):
                active.complete_source(
                    source.id,
                    source.contentHash,
                    key,
                    addresses,
                    content_address(to_canonical_json(source.metadata).decode()),
                )
            return report()
        except (
            ValueError,
            AdapterMissing,
            ChunkerError,
            JavaParserMissing,
            JavaParserVersionMismatch,
        ) as exc:
            category = StageErrorCategory.CONFIGURATION
            message = str(exc)
        except StageError as exc:
            category = exc.category
            message = str(exc)
        except SourceReadError as exc:
            category = StageErrorCategory.TRANSIENT
            message = str(exc)
        except (SourceAdapterError, JavaParserCorruptOutput) as exc:
            category = StageErrorCategory.PERMANENT
            message = str(exc)
        except Exception as exc:
            # Anything reaching this handler is outside the failure
            # vocabulary the pipeline documents for the operator (source
            # errors, configuration errors, retries). Treat it as an
            # internal programming bug rather than a permanent source
            # error so the operator can distinguish "the source is bad"
            # from "the code has a regression" without having to dig
            # through tracebacks. ``logger.exception`` ensures the
            # traceback lands in the diagnostic stream alongside the
            # ``INTERNAL`` category marker.
            category = StageErrorCategory.INTERNAL
            message = f"unexpected internal error: {exc!r}"
            if log_source_id == 'protected-source' or sensitive_text(message):
                log.error('stage=%s source=protected-source category=internal_error exc_type=%s', stage, type(exc).__name__)
            else:
                log.exception(
                    "stage=%s source=%s category=internal_error exc_type=%s",
                    stage, log_source_id, type(exc).__name__)
        if log_source_id == 'protected-source' or sensitive_text(message):
            message = 'Protected source diagnostic withheld'
            log_source_id = 'protected-source'
        stages.append(
            StageOutcome(
                stage,
                False,
                0,
                0,
                error_category=category.value,
                error_message=message,
                source_id=source.id,
                outcome="failed",
            )
        )
        log.warning(
            "stage=%s source=%s category=%s error=%s",
            stage,
            log_source_id,
            category.value,
            message,
        )
        return report(category.value, message)

    def run_many(self, sources, project_root, *, cancellation=None, cache=None, worker_limit=None, on_report=None):
        from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
        import logging
        log = logging.getLogger(__name__)
        active = cache if cache is not None else self._cache
        reports = []
        workers = self.parse_workers if self._parallel_safe and hasattr(active, "source_buffer") else 1
        if worker_limit is not None:
            workers = min(workers, worker_limit)
        fatal_categories = {"configuration_error", "internal_error", "cancelled"}

        def accept(result):
            reports.append(result)
            return result.error_category not in fatal_categories

        diagnostics = self.last_admission = {
            "cpu_worker_limit": workers, "peak_pending_workers": 0,
            "peak_reserved_bytes": 0, "minimum_memory_budget_bytes": None,
            "serialized_sources": 0, "unknown_estimates": 0,
            "memory_limited_sources": 0,
            "exclusive_drain_seconds": 0.0,
            "admission_wait_seconds": 0.0,
        }

        def execute(source, *, exclusive=False):
            cost = self.resource_pool.capacity if exclusive or source.family == "pdf" else 1
            with self.resource_pool.acquire(cost):
                result = self.run(source, project_root, cancellation=cancellation, cache=active)
            # Notify streaming consumers on completion, before deterministic
            # collection. Backpressure must not hold a parser's CPU token.
            if result.error_category in fatal_categories:
                if cancellation is not None:
                    cancellation.cancel()
            elif on_report is not None:
                on_report(result)
            return result

        if workers == 1:
            for source in sources:
                exclusive = False
                if worker_limit is not None:
                    available = self.memory_probe()
                    estimate = self.worker_peak_estimator(source)
                    exclusive = (available is None or estimate is None or
                                 estimate > available * self.memory_target_percent / 100)
                result = execute(source, exclusive=exclusive)
                if not accept(result):
                    break
            return tuple(reports)

        pending = {}
        completed = {}
        reserved = 0

        def collect(*, ordered=False):
            nonlocal reserved
            if ordered:
                # Close the oldest gap when the bounded reorder window fills.
                done = {min(pending, key=lambda future: pending[future][0])}
            else:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
            can_continue = True
            for future in sorted(done, key=lambda future: pending[future][0]):
                index, estimate = pending.pop(future)
                result = future.result()
                reserved -= estimate
                completed[index] = result
                can_continue &= result.error_category not in fatal_categories
            while len(reports) in completed:
                reports.append(completed.pop(len(reports)))
            return can_continue

        def ordered_reports():
            # Stop admission on a fatal report, but account for every submitted
            # job, including jobs that committed while the failure was observed.
            while pending:
                collect()
            return tuple(reports)

        try:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                for index, source in enumerate(sources):
                    if cancellation is not None and cancellation.is_cancelled():
                        break
                    available = self.memory_probe()
                    budget = None if available is None else max(0, int(available * self.memory_target_percent / 100))
                    estimate = self.worker_peak_estimator(source)
                    if estimate is not None and estimate <= 0:
                        estimate = None
                    if budget is not None:
                        previous = diagnostics["minimum_memory_budget_bytes"]
                        diagnostics["minimum_memory_budget_bytes"] = budget if previous is None else min(previous, budget)
                    # Unknown/oversized documents get exclusive admission. This bounds
                    # parallel allocations; it does not claim a hard per-source RSS cap.
                    serial = source.family == "pdf" or estimate is None or budget is None or estimate > budget
                    if serial:
                        diagnostics["serialized_sources"] += 1
                        if estimate is None or budget is None:
                            diagnostics["unknown_estimates"] += 1
                        elif estimate > budget:
                            diagnostics["memory_limited_sources"] += 1
                        log.info("source admission=serial source=%s estimate_bytes=%s memory_budget_bytes=%s",
                                 diagnostic_source(source), estimate, budget)
                        drain_started = time.monotonic()
                        while pending:
                            if not collect():
                                return ordered_reports()
                        diagnostics["exclusive_drain_seconds"] += time.monotonic() - drain_started
                        if not accept(execute(source, exclusive=True)):
                            break
                        continue
                    limited = False
                    while pending and (len(pending) >= workers or reserved + estimate > budget
                                       or index - len(reports) >= 2 * workers):
                        limited = limited or reserved + estimate > budget
                        wait_started = time.monotonic()
                        if not collect(ordered=index - len(reports) >= 2 * workers):
                            return ordered_reports()
                        diagnostics["admission_wait_seconds"] += time.monotonic() - wait_started
                    if limited:
                        diagnostics["memory_limited_sources"] += 1
                    pending[executor.submit(execute, source)] = index, estimate
                    reserved += estimate
                    diagnostics["peak_pending_workers"] = max(diagnostics["peak_pending_workers"], len(pending))
                    diagnostics["peak_reserved_bytes"] = max(diagnostics["peak_reserved_bytes"], reserved)
                while pending:
                    if not collect():
                        break
                return ordered_reports()
        finally:
            for future in pending:
                future.cancel()
            log.info("source admission summary=%s", diagnostics)
