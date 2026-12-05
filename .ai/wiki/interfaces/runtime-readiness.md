---
id: interfaces.runtime-readiness
title: Knowledge readiness gate contract
kind: interfaces
status: active
summary: Strict readiness guards freshness-sensitive tools. Browser and MCP semantic search can pin compatible published evidence during refresh.
sourceRefs:
  - pi_platform/ports/__init__.py
  - pi_platform/core/sync/readiness.py
  - openspec/specs/2026-10-04-bidirectional-canonical-runtime-sync/spec.md
maintenance:
  mode: authored
related:
  - interfaces.mcp-tools
---

# Knowledge readiness gate contract

The `KnowledgeReadinessPort` reports whether the current
hydrate and reconcile cycle is ready. Production semantic
retrieval also tracks the generation it can safely serve.

## State machine

`ReadinessSnapshot.consistent` is True iff:

- a successful `HydrateReport` has been recorded;
- a successful `ReconcileReport` has been recorded;
- `failure_reason` is empty;
- `in_progress` is False.

## Failure modes

- "no hydrate recorded yet" — initial state.
- "no reconcile recorded yet" — after hydrate, before
  reconcile.
- "branch switch could not reconcile" — explicit
  `record_failure(...)` after a failed reconcile cycle.
- "in progress" — `begin_refresh()` was called and the
  refresh has not yet `end_refresh()`ed.

## Tool-side enforcement

Freshness-sensitive MCP handlers consult
`pi_platform.core.sync.readiness.assert_ready(readiness)`
before fetching version-bound evidence. An inconsistent snapshot raises
`RuntimeNotReadyError` which the MCP server surfaces as a
typed error payload so the calling agent can branch
without parsing prose.

## Cross-version evidence

The gate's snapshot carries `current_head` and
`working_tree_fingerprint`. The MCP server cross-checks
the caller's requested evidence against the snapshot and
rejects attempts to serve evidence from a different
project version.
## Stable-tree retry and status

Failed version callbacks reset the accepted monitor baseline, including explicit
refresh requests against unchanged content. A later polling tick retries without
requiring another edit. Before/after content comparison still rejects candidates
built while sources change. Generated `distribution/sbom/` output is excluded
from discovery; genuine distribution source files remain included.

Status exposes the published semantic `cache_entries` (active chunks),
`canonical_cache_entries` separately, `active_sources`, `semantic_backend`, and
retrieval statistics. Project version reports the readiness fingerprint and
published model revision. Failure/readiness remain visible while a refresh runs.

## Embedding failure recovery

The deployment regression injects an embedding error and retries bootstrap with
unchanged sources, the same service and cache. Successful publication clears
both the in-memory reason and persisted readiness reason, retaining chat settings.
A sticky first-error state was not reproduced. Prefer in-process UI reindex or
service restart after fixing the embedding runtime; canonical-only hydrate is
not a serving semantic-index rebuild. Do not erase the cache as routine recovery.

## Published semantic reads during refresh

The production browser search and MCP `project.search` / `project.retrieve_context`
can read a pinned published runtime while the strict readiness gate is false.
The served generation must still match the checkout revision, branch and
retrieval policy. A change to source confidentiality or runtime configuration
blocks use of that generation. The result reports the serving generation and
whether it is stale. Freshness-sensitive tools still consult strict readiness.
