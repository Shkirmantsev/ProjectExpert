# Production indexing recovery

This is a staged implementation of the user-supplied production indexing V2
design. The active change is
[implement-production-indexing-resume](../openspec/changes/implement-production-indexing-resume/proposal.md).
Existing accepted requirements remain in [CURRENT](../openspec/CURRENT.md).
Fresh source and kit defaults select the resumable engine, parallel source
parsing and embedding batches. Production promotion is still blocked by the
release gates below; the engine never silently falls back to a legacy rebuild.

## Run and observe

For a direct CLI process, set these variables in its environment:

```bash
export PI_INDEX_ENGINE=resumable
export PI_INDEX_PARALLEL=1
export PI_EMBED_BATCHING=1
```

Compose operators set the corresponding values in `deployment.env`; the kit
forwards these switches into the application. Fresh defaults are `resumable`, `1`,
and `1`; explicit operator settings remain effective. Existing environments are
preserved. See the [selective migration procedure](../distribution/deployment/README.md#selective-environment-migration)
for preview, backup and rollback. Source defaults are not a claim of completed
pinned-model performance or target-platform acceptance.
The standalone indexer defaults to `PI_INDEX_REQUIRE_COMPLETE=1`. The kit's
Make targets pass `0` by default through `ALLOW_SKIPPED_SOURCES=1`, allowing
local results with `source_failures` and `source_coverage`. Set
`ALLOW_SKIPPED_SOURCES=0` for a strict Make launch. The source stage records
`complete_with_skips`. Permissive mode allows export of successful, eligible
sources and records coverage in the manifest. Strict mode requires complete
source coverage.

The public `index_repository()` signature and existing `runtime.extra` fields
are preserved. The runtime remains unpublished until the existing caller
validates the source version and commits its snapshot. Caller publication now
holds the indexing lock and rejects candidates superseded by a newer fence.

`GET /api/v1/indexing-status` includes `indexes.retrieval.indexing_progress`:
job identity, fence, state, active stage, total/completed/failed/degraded counts
and update times. Counts follow committed sources/vector batches, exact rows
and completed graph shards. No unmeasured ETA is presented. Source admission
reports bounded CPU workers and estimated queued memory through runtime metadata.

## Import and live retrieval

The ordinary serving lifecycle uses a portable snapshot from the current
checkout when opening the local index. On a cold start it can publish compatible
parsed text and saved vectors before reconciling missing inputs. It uses exact
and keyword search when no compatible vectors are ready. The UI and MCP expose
pending coverage, and a later same-checkout refresh keeps the compatible published
generation readable. Checkout and retrieval-policy changes still fence evidence.

The browser uses **Update local index** for incremental refresh. **Restore saved index**
and the administrative `knowledge/restore` endpoint require a complete compatible
snapshot, like `canonical restore-only`. They report missing coverage without parsing
sources, running OCR or creating embeddings. A partial imported generation
cannot replace the safe Git snapshot through export.

## Durable boundaries

`indexing-state.sqlite` stores immutable canonical payloads, source summaries,
source-version ownership, candidate generation membership, jobs, stages and a
monotonic builder fence. WAL, FULL synchronous writes, foreign keys and startup
quick-check are mandatory. Reads verify persisted checksums. A worker's private
source buffer becomes visible only when its final completion transaction commits.
Cancellation or failure discards the private buffer. An OS advisory lock prevents
simultaneous builders; an old heartbeat never authorizes taking a live lock.

Source compatibility includes its bytes, pipeline key and metadata. Deleted
sources and old source revisions do not enter the new candidate. Previous
candidate memberships are preserved. Canonical payloads use full serialized
hashes in the durable driver: the legacy raw-text projection key intentionally
omits metadata and cannot safely identify an immutable complete record.

On first resumable use, legacy `ingestion.json` is backed up as
`ingestion.pre-resumable.json` and imported source by source. Orphaned records
are ignored; the original JSON and existing embeddings stay intact. A different
pre-existing migration backup fails closed. A bounded standard-library reader spools legacy records into temporary SQLite
tables, then imports one complete source at a time. Both migration and production
reads avoid reconstructing the whole legacy cache; individual legacy entries
above 64 MiB fail with a bounded-migration diagnostic.

Exact FTS uses committed idempotent batches in `<hash>.building.sqlite`,
reconciles authoritative row hashes, checkpoints and backs up into a standalone
closed database, verifies integrity/counts, fsyncs, then promotes on the same
filesystem. It never renames a main file still dependent on a live WAL. Graph
records are grouped by deterministic shard and each shard is atomically written
once; restarts verify checksums and reuse completed shard bytes. The separate
BM25 index is still rebuilt in memory and reported as the sparse stage.

Vector reuse remains profile-scoped in `indexes/embeddings.sqlite`. Batches
cover cache lookups, role-aware requests, segment aggregation, validation and
SQLite persistence. HTTP text requests can contain multiple strings; images
remain isolated. The conservative UTF-8 token bound may produce smaller batches
than an exact local tokenizer. Committed vectors survive a failed dense build.

## CPU and parsing

The default CPU budget is 80% of the tightest detected affinity, host or cgroup
capacity. A shared token pool bounds concurrent source tasks. Memory admission
uses host/cgroup remaining memory and conservative source estimates; unknown or
oversized sources run alone. These estimates do not enforce a hard RSS ceiling.
Default stateless adapters use bounded threads; Java remains in crash-isolated
subprocesses. With `PI_INDEX_PARALLEL=1` (the default), PDF/Docling
workers can overlap with regular parsing. With `PI_PDF_WORKERS=auto`, the
scheduler initially budgets up to four workers with up to two threads each.
Memory availability and the CPU share allocated to PDF work can reduce that
count. Set numeric `PI_PDF_WORKERS` and `PI_PDF_THREADS` for an explicit
request. The default `PI_PDF_WORKER_REUSE=1` allows each isolated worker to
process at most two sources before it exits. On an existing kit, replace
legacy worker/thread pins of `1` with `auto` to opt in to these defaults. The
kit upgrade preserves local settings. Workers return checksummed bounded source spools; only the coordinator
commits complete canonical results. Actual model RSS and OS acceptance remain
release gates. No fixed parse-speed improvement is claimed.

Native Java parser corruption, crash or exhausted parsing failure can retain
explicitly degraded source text without AST-derived entities/edges. Required
parser configuration errors still fail. HTML and permitted legacy text support
BOM/UTF-8 and bounded cp1252/Latin-1 fallback with decoding provenance; binary
input is rejected. DOCX and PPTX have bounded OOXML text extraction; XLSX and
legacy binary Office formats are explicitly unsupported. Extraction does not
claim Office layout/table understanding.

## Recovery and rollback

Stop the application before restoring state; the builder lock cannot evict
serving query handles. Use [state operations](INDEXING_STATE_RECOVERY.md) for
verified SQLite backup/restore, including interrupted restore recovery. A restore
journal blocks indexing until recovery completes. Existing vector namespaces
remain reusable. Failed candidates never replace served exact/graph/dense
artifacts. Canonical project sources are not part of generated-state restoration.

For code rollback, restore the previous immutable application/kit image and its
matching state backup. Switching `PI_INDEX_ENGINE=legacy` deliberately reuses the
retained JSON; work completed only by the new engine is absent from that JSON.
It is an operator rollback, not automatic recovery presented as resumed work.

Generation cleanup is an explicit, journaled operator command; automatic GC
remains disabled. It preserves durable active/previous publication pointers,
newest ready and compatible unexpired attempts, and shared canonical payloads.
Prepared publication intents protect candidates across a crash between filesystem
snapshot commit and SQLite pointer update; unresolved intents remain retained.
Runtime artifact files are retained until a reader-safe deletion protocol exists. Disk preflight reserves candidate room using source size, 64 MiB minimum
and one percent free space. Later SQLITE_FULL/IO errors still abort the candidate.
Managed workspace checkpoints also retain the new indexing state and exclude
concurrent builders. Manage old artifacts offline after verified backup; never delete files used by
an active reader. Bounded automatic generation/artifact GC is not implemented.

## Deployment and release limits

Liveness now checks `/health`; `/health/ready` remains separate and optional
wait-ready scripts can await retrieval. Existing HTTP startup already ran ahead
of indexing. Host public roots are collected and merged with image roots; TLS
verification stays enabled. Engine registry trust must be fixed before any pull;
container roots cannot repair bootstrap trust. Windows and WSL source defaults
choose the managed volume; explicit workspace configuration retains precedence.

The offline remediation now requires mandatory digest-addressed seeding before
setup and startup, local-only model/PDF/tokenizer/torch consumers, native Windows
OCI extraction, and network-denied production promotion gates. The
[asset lock](../distribution/assets/assets-lock.json) is reviewed. Trusted CI now
resolves/builds/publishes its image and generates the immutable release record
automatically; the Git release JSON is an unbound source template. Real registry
publication remains unverified locally, but no manual hash entry or metadata PR
is required. Deployed clients still fail closed on missing assets and never
download upstream weights. See [release instructions](../distribution/assets/README.md).
Existing data is preserved, and explicit kit upgrades preserve deployment.env
while diagnosing missing or mismatched release pins.

The old fixed 1.10 accelerator threshold is removed. Managed Auto now retains
three actual query-corpus throughput rounds and scopes its evidence to the live
controller session; query measurements do not certify document-index throughput. Evidence-based resource
policy requires supported, healthy, admitted, quality-validated resources and
repeated measurements with matching workload/runtime identities. Existing Hybrid
means GPU backbone plus CPU projector, not parallel multiendpoint embeddings.
The optional `MultiEndpointEmbeddingModel` and factory API accept only explicit
pre-authorized endpoints, exact live identities and distinct physical devices.
Their document-workload benchmark requires numerical, individual and combined
top-k parity plus repeated combined throughput above all standalone samples.
Dispatch bounds in-flight work, preserves order and retries only missing work.
Linux and Windows managed Auto can provide independent routes to the adapter
for document cache misses. The indexer qualifies the available combinations
using repeated timed trials, after at least 1,024 uncached text requests on a
cold decision. The same embedding identity, durable cache, bounded warmup and
generation publication apply with any number of workers. Queries and media
remain on the primary endpoint. Set `PI_EMBED_MULTI_BACKEND=0` to use only the
primary route. Strict restore and cache-only updates generate no benchmark
vectors.

Release remains blocked on actual packaged SQLite safety verification, real
pinned llama batching/tokenizer and Docling offline smoke, complete licensed OCI
assets, physical CPU/CUDA/Vulkan comparisons, Windows PowerShell 5.1/7 with both
Rancher and Docker Desktop, OS power-loss/disk-full/corruption testing and the
large-corpus benchmark.

During refresh, semantic search, task context, and the UI source and graph views
may serve a pinned previous generation when HEAD, branch, and retrieval policy
still match. Responses label the serving generation. Write operations and stale
requests for an explicit version remain gated. See the
[follow-up design](../openspec/changes/repair-production-ingestion/design.md#migration-review-follow-up)
for rejected-input isolation and bounded disk work.

A warm Git export stages changed portable v2 objects and reuses unchanged record
bodies in a private SQLite cache. It still scans and validates the selected
corpus. Managed runtime backups transmit only missing host blocks after the
initial incremental checkpoint. The receiver verifies the complete generation
before pruning older data and can still restore v1 checkpoints.

In parallel mode, the isolated PDF pool can run alongside regular source
parsers even when configured for one PDF worker. Managed GGUF text vectors
from regular sources and finalized text-only PDF projections can be persisted
during parsing for chunks without portable vector candidates in the active profile.
The resulting candidate is published only after the full selection is
validated. Mixed image/text jobs expose separate progress and keep text batches
packed. The projector stays on CPU until physical accelerator acceptance.

## Reproducible fixture check

`python scripts/benchmark_indexing.py` writes a local report for identical generated
Markdown input across legacy, resumable serial and resumable parallel modes, with
cold/warm runs and canonical-generation equivalence checks. The fixture explicitly
uses hashing embeddings; its wall times do not represent production Gemma/Docling
or EdkWmsXTotal throughput. Reports stay under `tmp/local/indexing-benchmark/`.

## Automatic CI asset resolution

Trusted merges now resolve or build/publish the reviewed asset pack automatically
and hand off its actual registry digest to smoke and kit builds in the same run.
No manual checksum entry or second release-metadata PR is needed. See the
[automatic release flow](../distribution/assets/README.md#automatic-release-after-merge).
The source release JSON is an unbound template; generated CI/kit records carry
the actual immutable identity. Successful remote publication remains observed
evidence, not something inferred from source changes.

## Git-portable canonical snapshots

The opt-in [portable snapshot workflow](GIT_PORTABLE_CANONICAL_SYNC.md) exports
approved published source results as bounded text and imports compatible results
before parsing on another checkout. SQLite backups remain local recovery state.

## Endpoint failures and restore coordination

An embedding dependency failure carries a separate retry state with no failed
file count. Operators can read the operation, error class, attempts and next
retry in the administrative knowledge status response. A transient GGUF
failure with a health probe can resume after the authenticated model route
recovers. After exhausting candidate retries, the in-process probe runs at
most once per minute and generates no embeddings. After application restart,
an explicitly suspended failure may require Reindex.

Restore requests can wait for active indexing or request a cooperative yield
using the restore confirmation. Wait and verification messages appear in
the job status. Source and embedding batch boundaries allow pending work to
yield before publication. Atomic commits drain under their existing fences.
Cold restore reports the selected reuse or fallback decision in the launcher log.

`PI_PDF_WORKER_REUSE=1` allows one isolated converter process to handle at
most two PDF sources during an indexing pass. Each source has its own spool,
timeout and commit. The default retains one process per source. Reuse
requires sufficient memory admission under the same worker limit. Compare
RSS and wall time on the same corpus before enabling it in production.

## Pausing work and reducing refresh churn

Choose **Pause** under **Local index** or run `make platform-pause` in the
deployment kit. Use **Unpause** or `make platform-unpause` to continue.
The standalone client accepts `project-intelligence indexing pause` and
`project-intelligence indexing unpause`, with `--port` for a custom loopback
port. Use `PI_UI_TOKEN` in the client's environment if the server requires
administrator authentication. Pausing survives an application restart and
lets in-flight indexing reach a checkpoint. Existing search can continue
while the service is running, so its embedding model may remain in memory.

Use **Local index → Source exclusions** to change the administrator's
local masks. Defaults include `*.log`, `*.LOG`, rotated variants, and JVM
crash dump names. These filters apply to discovery and refresh detection,
including managed volumes. To prevent a large omitted file from even being
copied into a managed workspace, also configure the host agent's
`PI_WORKSPACE_EXCLUDE`.

Completed source outputs and vectors are reused by identity. Portable Git
export and the host checkpoint protocol reuse already stored objects and
blocks. Unchanged graph shards share filesystem storage where hard links are
supported, and checkpoints include only the active and previous published
graph and exact indexes. The local exact candidate still needs a standalone
SQLite file to preserve concurrent search and rollback. Obsolete files on
the engine and the allocated size of a WSL virtual disk do not shrink simply
because a new checkpoint excludes them. Run `make platform-index-artifacts`
for a cleanup estimate. Stop the serving application and any separate MCP
readers before running it with `INDEX_ARTIFACT_APPLY=1`. The command protects
the active and previous publications and recent compatible resumable jobs. The byte estimate
is logical file size, which can include shared graph blocks.

PDF extraction preserves text from the native layer. If Docling returns no
textual elements for a page with native text, PDFium supplies that page's
text. OCR is enabled for conversion windows that include scanned pages.
The `project-intelligence` MCP returns source paths in
`project.retrieve_context` provenance, with a page or line when available.
