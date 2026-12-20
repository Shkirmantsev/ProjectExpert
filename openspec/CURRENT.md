# Accepted project state ("actual is")

This is the central entry point for this repository's agreed current requirements.
The linked specs are canonical; this inventory does not duplicate their content.
The Wiki explains observed implementation. Report any discrepancy between specs
and implementation explicitly. Proposed changes are excluded from this view.

## Framework-provided capabilities

The following accepted capabilities describe the local development harness.
The release repository no longer includes the harness implementation. Its
accepted specifications have not yet been reconciled with that distribution
change, which is tracked in the active change documentation.

| Accepted capability | Canonical requirements |
|---|---|
| Project initialization | [Spec](specs/2026-09-07-project-initialization/spec.md) |
| Session handoff | [Spec](specs/2026-09-07-session-handoff/spec.md) |
| Skill integration | [Spec](specs/2026-09-07-skill-integration/spec.md) |
| Portable harness tooling | [Spec](specs/2026-10-03-portable-harness-tooling/spec.md) |
| Harness command lifecycle | [Spec](specs/2026-10-04-harness-command-lifecycle/spec.md) |
| OpenSpec governance | [Spec](specs/2026-10-03-openspec-governance/spec.md) |

## Project product capabilities

| Accepted capability | Canonical requirements |
| --- | --- |
| [Project knowledge repository layout](specs/2026-10-04-project-knowledge-repository-layout/spec.md) |
| [Canonical knowledge schema](specs/2026-10-04-canonical-knowledge-schema/spec.md) |
| [Git version aware runtime](specs/2026-10-04-git-version-aware-runtime/spec.md) |
| [Bidirectional canonical runtime sync](specs/2026-10-04-bidirectional-canonical-runtime-sync/spec.md) |
| [License governance](specs/2026-10-04-license-governance/spec.md) |
| [Content addressed processing](specs/2026-10-04-content-addressed-processing/spec.md) |
| [Context enrichment](specs/2026-10-04-context-enrichment/spec.md) |
| [Document source adapters](specs/2026-10-04-document-source-adapters/spec.md) |
| [Ingestion pipeline driver](specs/2026-10-04-ingestion-pipeline-driver/spec.md) |
| [Python dependency intelligence](specs/2026-10-26-python-dependency-intelligence/spec.md) |
| [Jar dependency intelligence](specs/2026-10-04-jar-dependency-intelligence/spec.md) |
| [Dependency research](specs/2026-10-28-dependency-research/spec.md) |
| [JavaScript dependency intelligence](specs/2026-10-28-javascript-dependency-intelligence/spec.md) |
| [Local source inbox](specs/2026-10-04-local-source-inbox/spec.md) |
| [Openspec change adapter](specs/2026-10-04-openspec-change-adapter/spec.md) |
| [Semantic structural chunking](specs/2026-10-04-semantic-structural-chunking/spec.md) |
| [Structured code intelligence](specs/2026-10-04-structured-code-intelligence/spec.md) |
| [Embedded storage selection](specs/2026-10-04-embedded-storage-selection/spec.md) |
| [Runtime store](specs/2026-10-04-runtime-store/spec.md) |
| [Sparse index](specs/2026-10-04-sparse-index/spec.md) |
| [Dense index](specs/2026-10-04-dense-index/spec.md) |
| [Full text index](specs/2026-10-04-full-text-index/spec.md) |
| [Sharded graph](specs/2026-10-04-sharded-graph/spec.md) |
| [Graph expansion](specs/2026-10-04-graph-expansion/spec.md) |
| [Provenance state model](specs/2026-10-04-provenance-state-model/spec.md) |
| [Freshness tracking](specs/2026-10-04-freshness-tracking/spec.md) |
| [Embedding model](specs/2026-10-04-embedding-model/spec.md) |
| [Hybrid retrieval](specs/2026-10-04-hybrid-retrieval/spec.md) |
| [Multi stage retrieval](specs/2026-10-04-multi-stage-retrieval/spec.md) |
| [Graph expansion production](specs/2026-10-04-graph-expansion-production/spec.md) |
| [Reranker port](specs/2026-10-04-reranker-port/spec.md) |
| [Metadata filters](specs/2026-10-04-metadata-filters/spec.md) |
| [Context assembler](specs/2026-10-04-context-assembler/spec.md) |
| [Retrieval benchmark](specs/2026-10-04-retrieval-benchmark/spec.md) |
| [Query orchestrator](specs/2026-10-05-query-orchestrator/spec.md) |
| [Local LLM port](specs/2026-10-05-local-llm-port/spec.md) |
| [Task context builder](specs/2026-10-05-task-context-builder/spec.md) |
| [Capability discovery](specs/2026-10-05-capability-discovery/spec.md) |
| [Retrieval first policy](specs/2026-10-05-retrieval-first-policy/spec.md) |
| [MCP server](specs/2026-10-07-mcp-server/spec.md) |
| [Skill distribution plane, including Skills over MCP](specs/2026-10-07-skill-distribution-plane/spec.md) |
| [Agent skill canonical](specs/2026-10-07-agent-skill-canonical/spec.md) |
| [Version compatibility handshake](specs/2026-10-07-version-compatibility-handshake/spec.md) |
| [Codex plugin package](specs/2026-10-07-codex-plugin-package/spec.md) |
| [Claude Code plugin package](specs/2026-10-07-claude-code-plugin-package/spec.md) |
| [OpenCode plugin package](specs/2026-10-07-opencode-plugin-package/spec.md) |
| [Generic agent bundle](specs/2026-10-07-generic-agent-bundle/spec.md) |
| [Agent adapter contract](specs/2026-10-07-agent-adapter-contract/spec.md) |
| [Plugin supply chain security](specs/2026-10-07-plugin-supply-chain-security/spec.md) |
| [Control Registry](specs/2026-10-08-control-registry/spec.md) |
| [Hook Runtime](specs/2026-10-08-hook-runtime/spec.md) |
| [Policy Engine](specs/2026-10-08-policy-engine/spec.md) |
| [Secret Provider](specs/2026-10-08-secret-provider/spec.md) |
| [Audit Log](specs/2026-10-08-audit-log/spec.md) |
| [Feature Flags](specs/2026-10-08-feature-flags/spec.md) |
| [UI Extension Registry](specs/2026-10-08-ui-extension/spec.md) |
| [Capabilities](specs/2026-10-08-capabilities/spec.md) |
| [Enterprise Security Boundary](specs/2026-10-11-enterprise-security-boundary/spec.md) |
| [Human interface web UI, including applied embedding controls and optional API authentication](specs/2026-10-11-human-interface-web-ui/spec.md) |
| [OKF wiki profile distribution](specs/2026-10-11-okf-wiki-profile-distribution/spec.md) |
| [One-click distribution](specs/2026-10-11-one-click-distribution/spec.md) |
| [A2A adapter](specs/2026-10-12-a2a-adapter/spec.md) |
| [User onboarding](specs/2026-10-28-user-onboarding/spec.md) |
| [External coding agent integration](specs/2026-10-12-external-coding-agent-integration/spec.md) |
| [Integration quality gates](specs/2026-10-12-integration-quality-gates/spec.md) |
| [Retrieval candidate selection](specs/2026-10-16-retrieval-candidate-selection/spec.md) |
| [Portable inference runtime and bounded managed child control](specs/2026-10-25-portable-inference-runtime/spec.md) |
| [LLM Wiki curated knowledge](specs/2026-10-25-llm-wiki-curated-knowledge/spec.md) |
| [Retrieval trace](specs/2026-10-16-retrieval-trace/spec.md) |
| [Embedding execution profile](specs/2026-10-16-embedding-execution-profile/spec.md) |
| [Rich document graph](specs/2026-10-16-rich-document-graph/spec.md) |
| [Resumable document ingestion](specs/2026-10-16-resumable-document-ingestion/spec.md) |
| [Production runtime configuration resolver](specs/2026-10-18-production-runtime-configuration-resolver/spec.md) |
| [Embedding port query/document roles](specs/2026-10-18-embedding-port-query-document-roles/spec.md) |
| [Real EmbeddingGemma 2 binding](specs/2026-10-18-real-embeddinggemma2-binding/spec.md) |

| [Semantic index service](specs/2026-10-18-semantic-index-service/spec.md) |
| [Real USearch dense backend](specs/2026-10-18-real-usearch-dense-backend/spec.md) |
| [Unified production retrieval composition](specs/2026-10-18-unified-production-retrieval-composition/spec.md) |
| [Persisted runtime snapshot reconciliation](specs/2026-10-18-persisted-runtime-snapshot-reconciliation/spec.md) |
| [Repository source discovery incremental](specs/2026-10-18-repository-source-discovery-incremental/spec.md) |
| [Real Docling PDF adapter and hybrid chunker](specs/2026-10-18-real-docling-pdf-adapter-and-hybrid-chunker/spec.md) |
| [One-command production UX](specs/2026-10-18-one-command-production-ux/spec.md) |
| [Production capability and release gates](specs/2026-10-18-production-capability-and-release-gates/spec.md) |

These product capabilities define the foundation, ingestion,
storage, retrieval, orchestration, agent integration,
control plane, security, distribution, A2A and quality-gate
phases of the v0.8 Project Intelligence Platform. The Phase 10
capabilities close the v0.8 roadmap and ship the v1.0 release
evidence (container image tag, OCI artefact, distribution
bundles). The 2026-10-16 capabilities are the v0.8 refinement
adopted from the `improve-ingestion-retrieval-local-models`
change (Change Packages A–J + H). Create new specs through the
OpenSpec workflow (`openspec/changes/<id>/` →
`openspec/specs/YYYY-MM-DD-domain-capability/`) and link them
here when adopted.

Maintain this inventory with every accepted addition, retirement or identity
migration. Dates record first acceptance, not the latest edit. Run
`python harness.py openspec-check` to verify its completeness and naming.
## Production reconciliation adoption — 2026-10-22

Existing capability identities retain their original dates. The current Gemma
binding now requires image-aware loading, one-command startup records effective
model settings before snapshot identity, CPU distribution provisions model/OCR
assets automatically, and license governance accepts only the exact approved
closure. These contracts have local implementation evidence. The broader
`ship-portable-oci-deployment` change remains active: physical GPU/Windows
acceptance and remote GHCR publication are not completed or certified here.

## Clean-install reliability adoption — 2026-10-25

MCP now provides standard handshake metadata, argument schemas and stateless
Streamable HTTP semantics. Refresh failures retry on stable trees; generated
SBOMs do not invalidate content identity, and status reflects published semantic
state. At that historical adoption, the deployment kit defaulted to pinned Qwen Q4_K_M on a managed CPU sidecar (superseded by the Gemma consolidation below),
loads document assets only for PDFs, and supports GPU device preflight/selection.
Native CPU deployment remains selectable. Java parsing and safe incomplete-cache
cleanup are included. Existing capability identities are retained; the verified
change is archived as `2026-10-25-fix-clean-install-runtime`. Physical GPU/Windows
and remote publication acceptance remain separate from these software checks.

## EmbeddingGemma 2 consolidation and portable inference runtime — 2026-10-25

ProjectExpert ships one embedding model: EmbeddingGemma 2 in the pinned `Q8_0`
quantisation, with the pinned `Q8_0` multimodal projector. Text, image, audio and
video embeddings are served through one portable `llama.cpp` runtime. The
retired alternative model is no longer selectable, no longer a deployment setup
option and no longer a production-enabled licence record; the capability
`real-qwen3-embedding-binding` is retired.

The inference runtime policy is owned by the platform: the candidate backends
are probed, a candidate is selected only when the runtime reports a usable
device, a software rasteriser is never selected, and an unavailable GPU is a
downgrade to the validated CPU profile rather than a startup failure. The
runtime flags are passed as an explicit argument vector because the runtime's
environment-variable names differ from its flag names.

The capability `portable-inference-runtime` records this behaviour. The
verified change is archived as
`2026-10-25-consolidate-embeddinggemma2-and-autoconfigure-inference`. Physical
CUDA, Vulkan and Windows acceptance remain conditional: they were not
available on the verification host.

## Rerank decision propagation and the LLM Wiki — 2026-10-25

The reranker's decision now survives the handover to the selection stage: a
reranked hit carries the reranker's own score and rank, the retrieval score is
preserved for fallback and diagnostics, and the selection orders by the rerank
decision. Reranking became operator-controllable: BM25-light is active by
default, the policy can switch it off, a query can override it, and a failing
reranker degrades to the pre-rerank order in every pipeline path. A text-only
reranker no longer demotes a media candidate.

The LLM Wiki is the canonical, curated knowledge layer of a project: an OKF
v0.2 bundle under `project-knowledge/wiki/` that a CALLING LLM writes through
new MCP tools. A page is validated against the OKF profile before it is
stored, the write is atomic and path-bound, every write is audited in the
reserved log, and a curated page becomes part of the searchable corpus. The
capability `llm-wiki-curated-knowledge` records this behaviour. The verified
changes are archived as `2026-10-25-fix-rerank-decision-propagation` and
`2026-10-25-add-llm-wiki-curated-knowledge`.

## Runtime review and Python dependency intelligence — 2026-10-26

Static Python manifests, source/stubs and wheels now supply searchable dependency
and API evidence without executing target code. Constraints and markers remain
unresolved; exact wheel metadata is not transitive resolution or license approval.
Standalone container/Make startup defaults to native Gemma, while the kit keeps
managed GGUF. Wiki path checks, unique atomic temporary files, audit failure
reporting, published-version monitoring and measured Linux device selection were
hardened. See [review evidence](../docs/RUNTIME_PYTHON_REVIEW.md).

These software contracts do not close physical hardware or remote publication
acceptance in the active `ship-portable-oci-deployment` change. Historical hardware
statements above describe their respective verification runs, not universal limits.

The completed review change is archived as
`2026-10-26-add-python-dependency-intelligence`; its evidence and limits are retained.

## Dependency research, Wiki enrichment and onboarding — 2026-10-28

One shared dependency research service now answers dependency
questions for Java, Python and Node with bounded, evidence-backed
graphs, symbols and code. The MCP tools and the A2A adapter call that
one service, so their answers match; a research request over A2A uses
a versioned envelope and an unknown operation is rejected instead of
succeeding as an acknowledgement. The historical Maven lookup keeps
its argument shape and now answers from the real graph.

Acquisition is an explicit, policy-controlled operation: an approved
source, an exact name and version, a verified digest, a redirect that
stays on the approved hosts and a bounded download. Inspection never
reaches the network and never runs dependency code. A disassembly is
labelled as a disassembly, a decompilation as a reconstruction, and no
decompiler is bundled.

The curated Wiki accepts a research enrichment with a content
revision precondition: a page that changed in the meantime produces a
conflict instead of an overwrite. The provenance of the research is
stored with the page, a changed dependency marks the recorded evidence
stale, and the write result separates the stored state from the
indexed state.

The exported deployment kit is help-first: bare `make` lists the
commands and changes nothing, startup is explicit, the reported
address is the effective one, and every launcher invocation uses the
complete Compose topology so the healthy sidecars are no longer
reported as orphans. Nothing is deleted automatically.

The README and the new user, architecture and dependency-research
guides describe the current behaviour. The completed change is
archived as `2026-10-28-improve-dependency-research-and-onboarding`;
its evidence, the scenario-to-test table and the environment
limitations are retained there.


## Container search UI and local inbox repair — 2026-10-30

The browser now exposes observable initialization/reindex work, current Gemma
bindings, readable evidence/Wiki results and truthful retrieval-only capability
explanations. Source listings follow the published search generation; readiness
refusals preserve the diagnostic. Open WebUI can receive finite SSE retrieval
completions without a generative chat model.

Automatic discovery and version monitoring include the configured local inbox
(default `tmp/local/source/`) using its promotion policy and document size limit.
Hydration excludes the inbox from Git; PDF projections preserve source policy
and classification on fresh and cached parses. Raw documents and runtime chunks
do not automatically become curated Wiki pages.

Existing capability identities are retained. The verified change is archived as
`2026-10-30-fix-container-search-ui`; its evidence includes an actual PDF → Docling
→ Gemma → USearch run, focused browser/runtime tests and the full harness gate.
Deployment requires a rebuilt/published image; the trade-analyzer instance was
observed read-only and was not upgraded by this change.


## Optional UI chat and active embedding mode — 2026-10-30

The optional chat form now persists a real OpenAI-compatible or Anthropic
connection on the server, supports a synthetic connection test, and adds grounded
answers after retrieval when explicitly enabled. Disabled/unavailable chat keeps
search usable. Provider keys remain private; endpoint-scoped operator consent,
egress classification, bounded requests and generation-readiness checks govern
context sharing. Both the custom UI and Open WebUI use this behavior.

The active embedding mode is separate from a requested Auto setting. Native
adapters report their loaded device; managed deployment overlays report their
selected CPU or GPU-plus-CPU-projector profile. The latter is labelled Hybrid,
with source and scope explained; unverified remote hardware is Unknown.

The verified change is archived as `2026-10-30-add-ui-llm-and-active-mode`.
External-provider transport was verified with local HTTP fixtures; no hosted
provider account, user LM Studio instance or new physical GPU was certified.


## Pre-run chat binding and target tmp inputs — 2026-10-30

The deployment kit now provides pre-run chat configure/status/test/disable Make
commands. `platform-start LLM=1` configures before startup, `LLM=0` disables before
startup, and an omitted flag preserves saved UI settings. CLI and UI share one
private file, so pre-run URL/model values remain visible and editable in the UI.
Keys are forwarded by environment name, redacted from output and Git-ignored even
before first hydration. Invalid configuration prevents the requested startup.

Untracked supported target `tmp/` documents now use LOCAL_ONLY and the local
source byte limit, recursively, alongside the existing configured inbox. Generic
scanning cannot bypass that limit. Generated `tmp/local/` state and known cache,
build/vendor and symlink trees remain excluded except explicit source inboxes.
Hydration locally excludes `/tmp/` from future Git additions without untracking
existing files; eligible input changes participate in version monitoring.

The verified change is archived as `2026-10-30-add-prerun-chat-and-tmp-input`.
Pre-run/UI round trips, Make order/failure/secret handling, private tmp search,
large-PDF discovery, limits and the full harness gate passed. No new real-model
or physical hardware acceptance is claimed by this change.

## Portable deployment runtime repair — 2026-11-03

The accepted portable-inference-runtime capability now requires equivalent
4096-token context/batch/microbatch defaults across native and managed launch
paths. The one-click-distribution capability adds an optional exported Open WebUI
profile and an explicit backed-up kit upgrade that preserves operator environment
settings. Adoption is archived as `2026-11-03-repair-portable-deployment-runtime`.
Same-cache embedding-failure retry is regression-verified; no cache deletion is
required for normal recovery. Real-model wide-input smoke and native hardware
execution remain release verification, not claimed local results of this task.

## UI runtime control adoption — 2026-11-04

Applied embedding binding/device selection, persistent operator overrides, live
mode reporting and clear optional API authentication are accepted. Managed Linux
control is limited to the fixed embedding child and exposed devices; no Docker
socket is granted. Native Windows host process control remains an explicit limit.
The change is archived as `2026-11-04-enable-ui-embedding-runtime-control`.

## Deployment kit ownership repair — 2026-11-06

Root-run POSIX export now repairs root-owned kit directories, managed regular
files and generated backups using the target project owner, while retaining an
explicit non-root kit owner. Operator contents, unrelated entries and linked
external ownership are preserved. The verified change is archived as
`2026-11-06-fix-deployment-kit-ownership`.

## Container cache ownership — 2026-11-06

Application containers targeting a POSIX project owned by a non-root user repair
the private cache at startup and run cache writers with the project UID/GID.
New files remain user-owned across indexing, administrative jobs and restart;
private model-key/cache access is retained. Host CLI behavior and canonical source
ownership remain unchanged. This needs the updated application image, not only
the exporter. Adopted as `2026-11-06-fix-container-cache-ownership`.

## Ownership-compatible deployment and Wiki modes — 2026-11-08

Compose application services now reject images lacking project-owner preparation
before CLI writers run, including overrides and invocation without deployment.env.
Supported default startup still needs no manual image or UID parameters. Published
kit verification checks its matching default image, and the real image smoke
checks MCP Wiki ownership/modes and cache ownership across restart. New POSIX Wiki
pages use 0644; atomic updates preserve existing ordinary access bits, including
private modes. Accepted in the existing one-click-distribution and
llm-wiki-curated-knowledge capabilities; archived as
`2026-11-08-prevent-deployment-owner-regressions`.

## Embedding storage throughput and local UI admission — 2026-11-24

The accepted UI, semantic-index, USearch and portable inference capabilities
include managed local browser administration without an operator-configured
API token, grouped dense writes, validated warm opens, bounded work for
approved document endpoints and a short verified Windows asset cache. The
phase is archived as `2026-11-24-improve-embedding-local-admin`.

## Optional UI token on all interfaces — 2026-11-24

The running application's `PI_UI_TOKEN` environment value determines browser
and API authentication. An absent or empty value grants administrator access
on every reachable interface. A configured value requires the matching
bearer. This supersedes launch-specific local credentials. Browser-origin
and operation approval checks are separate. Archived as
`2026-11-24-make-ui-token-optional`.

## Browser viewer and administrator access — 2026-11-24

A configured token protects administration and integrations. Viewer browser
search and browsing remain available, along with a limited view of index
status. The UI reveals administration only after server confirmation.
Archived as `2026-11-24-separate-ui-viewer-and-admin`.

## Continuous MCP knowledge and explicit Git restore — 2026-12-09

MCP and the browser can serve compatible published evidence while a local
update catches up. Explicit Git restore requires complete compatible data and
performs no parsing, OCR, embedding or runtime calibration. The accepted
graph and retrieval capabilities cover canonical dependency relations and
visible graph-stage diagnostics. MCP reports cited conflicts and queues
incremental semantic indexing after curated Wiki writes. The change is archived as
`2026-12-09-keep-mcp-knowledge-live`.

## Managed parallel document embedding — 2026-12-09

Managed Auto can qualify independent CPU, CUDA and integrated Vulkan
document workers on Linux and Windows. The primary route handles queries
and media. The UI shows Multi-device after compatible workers complete
independent document batches. The runtime and web UI requirements are
archived as `2026-12-09-enable-multi-device-embedding`. Physical throughput
acceptance remains hardware-dependent.
