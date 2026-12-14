---
id: architecture.resumable-indexing
title: Resumable production indexing
kind: architecture
status: active
summary: Default SQLite source checkpoints, generation readers and resumable artifacts with explicit production release limits.
---

# Resumable production indexing

Observed implementation is explained in the
[operator guide](../../../docs/PRODUCTION_INDEXING_RESUME.md), with the proposed
contract under [implement-production-indexing-resume](../../../openspec/changes/implement-production-indexing-resume/proposal.md).
Accepted current requirements remain in [OpenSpec CURRENT](../../../openspec/CURRENT.md).

The coordinator returns an unpublished candidate. A single builder holds the OS
cache lock; a monotonically increasing SQLite fence guards source commits and
caller-owned publication. Source-local buffers publish payload, ownership and
summary in one FULL-synchronous transaction. Generation membership, rather than
unscoped cache dictionaries, selects source records. Immutable record hashes
include metadata; payload and source-summary checksums are checked on reads.

Exact FTS batches and deterministic graph shards resume independently. Vector
batches use the existing profile namespaces. Prior artifacts and legacy input
remain retained; no automatic GC or silent legacy fallback runs. SQLite backup
and journaled restore operate on generated state, never canonical sources.

Fresh source and kit defaults now use resumable indexing, parallel parsing and
bounded embedding batches; explicit legacy settings remain supported. Deployment Make targets allow isolated file errors by default through
`ALLOW_SKIPPED_SOURCES=1`. Operators can require complete indexing with
`ALLOW_SKIPPED_SOURCES=0`.
The fenced source stage records indexed and skipped totals, including definitive
runtime input rejections. Permissive Git export carries the source coverage and
selects only indexed sources. Strict Git export requires complete coverage.
A bounded worker can build exact, graph and sparse artifacts while embeddings
run. Warm sparse updates reuse unchanged tokenized documents in the serving process.
An incremental FTS build seeds a private clone, changes only affected rows,
and promotes the closed candidate without creating a second database copy.
Search, task context, and UI graph and source reads share one published generation.

For supported text adapters, strict UTF-8 and BOM handling precede automatic
Windows-1251 and Windows-1252 fallback. The decoder records the selected
encoding and includes its revision in the source cache and retry identity.
See [source recovery](../../../docs/PRODUCTION_SOURCE_RECOVERY.md) for
overrides and operator diagnostics.

PDF and regular parsing share CPU admission and cancel their sibling on fatal
failure. Eligible committed text projections can warm the vector store while
parsers run. Mixed indexing windows distribute image work, and the GGUF adapter
packs text without singleton image calls splitting its batches.

Portable Git export reuses byte-identical installed objects and persists
unchanged canonical record bodies in its private cache. The existing v2 format
remains the Git interchange contract. Publication verifies content and switches
the root before removing obsolete generated objects it can attribute to the
previous root. Unowned and newly restricted objects require review.

Managed checkpoints transmit missing content blocks to a host store and retain
the v1 restore path. The most recent valid runtime remains recoverable if a new
checkpoint fails verification. This reduces future WSL writes and host transfer.

Existing operator environments remain preserved, with an explicit preview/backup migration. Source deployment now requires
verified offline asset seeding and fails closed when release pins/files are
missing. The licensed inventory is reviewed; actual registry publication remains unverified locally;
[release assembly](../../../distribution/assets/README.md) records the automatic
trusted-merge flow: computed reviewed-manifest hash, reuse/build/push, immutable
job outputs and generated matching-kit binding without a second metadata PR.
Full offline OCI asset release,
hardware acceptance and automatic artifact GC remain open;
the operator guide enumerates these differences from the supplied full design.
Do not infer production performance or complete release readiness from unit tests.

## Restore and embedding dependencies

The monitor serializes restore and refresh. An authorized restore can wait
or request a cooperative yield before publication. The administrative retry
state distinguishes endpoint dependency failures from file failures, with
bounded probing for a suspended GGUF route and one recovery attempt on
restart for a suspended transient endpoint. Restore escalation reuses the
active job. Interruption preserves completed vectors without consuming a
source retry. Mixed document windows keep media on the primary and record
completed text counts by backend in `document-pool.json`. See the
[operator guide](../../../docs/PRODUCTION_INDEXING_RESUME.md).
