# Design

Use a small immutable standard-library decoding policy loaded once per indexing job from private cache/config/source-encodings.json. Strict UTF/BOM precedence, reviewed fallback codecs only; conflicting matching rules fail closed. Match repository-relative paths, persist only effective codec identity in pipeline keys, never private review text. Existing portable importer already compares pipeline identities. Preserve parser parallel workers and original byte hashes.

Typed incomplete-ingestion failures drive the existing monitor, with private atomic failed-candidate status. Manual retry bypasses suspension; policy/source changes change candidate identity. Keep transient recovery. Workspace cancellation acts before transfer and at safe boundaries; never kill an importer during publication. Asset diagnostics retain network denial and exact validation.

## Reconciled deviations

Use the existing admin dispatcher/Reindex endpoints with one compact encoding-policy route, rather than all illustrative new endpoints. Keep retry coordination as a private atomic status alongside existing SQLite jobs; no new queue or schema migration. Preserve accepted fail-closed query readiness after failed refresh, retaining the durable last-good generation. General-purpose exclusion editing is deferred: defaults repair the observed duplicate worktrees in both scanners, while existing Go transfer exclusions remain explicitly separate. See verification.md for external work-PC gates.

The source inventory already contains a content digest. An empty image is
classified using the empty-byte digest before media projection, which avoids
an extra file read and prevents admission to an embedding batch. Genuine
model and transport failures retain their separate behavior.

## Migration review follow-up

Classified input errors trigger at most 16 splits per request window. Valid
vectors are persisted under their existing profile. A rejected source is removed
from the candidate's dense, exact, sparse and graph selection and from portable
export admission. The parsed source and compatible vectors remain available to a
later attempt. Endpoint failures use the monitor's existing bounded retry policy.

The serving adapter swaps retrieval, graph, sources, version and policy in one
handle. The UI source and graph views and MCP task context report their serving
generation. Exact-version reads and mutations still pass the strict gate during
refresh. Dependency research and placeholder MCP tools have independent
contracts and do not claim pinned behavior.

Exact, graph and sparse construction can overlap inference under the parallel indexing
budget. Exact FTS seeds from the previous artifact, scans for changed or removed
rows, and promotes the closed working database. It still copies one SQLite file. The
in-process sparse candidate reuses tokenized documents from the previous runtime
and rebuilds after a service restart.
Portable v2 keeps its hash-prefix buckets and byte encoding. Warm verification
hashes shards with up to four workers. Each dense build reuses one scoped SQLite
connection with short transactions. Vector export groups SQLite lookups and
checks metadata without another numeric-array JSON serialization. Staging validates
records in the original spool and hash-checks its output without replaying it
into a second SQLite spool. Publication still verifies staged records from disk.

Before Git export the service estimates spool and staging bytes and reserves
space. Backup checks host free space using the last verified size and streams v1
records under the generation fence. Only a database with an active WAL that
cannot be checkpointed needs a temporary standalone copy. The host verifies and
installs the full checkpoint before pruning. Existing v1 restore remains usable.

Restore rebuild parity without ANN, smaller canonical float32 representations,
Podman support, and representative physical GPU performance remain follow-up
work. The hosted Windows matrix verifies process ownership and shell boundaries
with fixtures.

## Incremental storage

The managed checkpoint wire envelope names SHA-256 blocks of up to 4 MiB.
The producer streams missing blocks and an ordered file map. Host storage is
namespaced per workspace, verifies every logical file and the active runtime's
identity, and publishes the generation marker after the verified blocks are
durable. Retention removes only unreachable blocks after manifest promotion.
Restore reassembles the existing v1 tar format before restoring into an inactive
volume, so pre-existing v1 backups remain usable. V2 backups require the updated
host agent and the adjacent block store.

The portable exporter keeps the v2 format and hash-prefix buckets. Private
export and publication verification reuse identical canonical bodies through a
SQLite record cache. Proposal selections and validation tables are temporary.
Staging may refer to already installed immutable files when their bytes match
the expected content. The new root is durable before retiring obsolete files
owned by the previous snapshot. A private cleanup receipt supports interruption
recovery. Policy and credential audits still run against retained bytes.
Complete semantic validation still scans selected records. This design reduces
writes and host transfer without changing physical WSL disk allocation rules.

## Parallel PDF and embedding follow-up

With parallel resumable indexing, the PDF subprocess controller and regular
parser share the CPU token pool. At least one slot stays available for regular
parsers, and fatal errors signal cooperative cancellation. PDF worker memory
admission and regular source estimates remain active. Unknown or oversized
regular sources acquire exclusive CPU admission before parsing. OOXML
estimates account for the parser's maximum expanded XML.

The managed production GGUF binding can persist text vectors from durably committed regular sources and finalized
text-only PDF projections during parsing. Candidate chunk IDs with portable
vectors for the active profile are deferred to the import decision.
There are at most two submitted batches and one pending group of up to 32
chunks. Writes use the same validated profile and retrieval-text hash as final
embedding. ANN insertion still occurs only after the final selection. PDF figure projections and their local image assets are finalized in the
candidate stage.

The GGUF adapter interleaves independently packed text batches with singleton
media calls and preserves original response positions. The indexer spreads
media across windows and reports per-lane completion and estimated effective
rate. The estimates include local reuse and shared endpoint time. GPU projector
offload remains on the existing CPU policy pending a separate real VRAM,
image parity and fallback acceptance run.
