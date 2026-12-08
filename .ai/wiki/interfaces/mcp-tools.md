---
id: interfaces.mcp-tools
title: MCP server tool contracts
kind: interfaces
status: active
summary: Phase 6 §36 MCP server — 17 semantic tools + describe_capabilities; thin adapter over the Phase 4 / 5 ports; readiness-gated read tools and trust-boundary-gated write tools.
sourceRefs:
  - project-intelligence-platform-architecture-v0.8.md#36
  - project-intelligence-platform-architecture-v0.8.md#47
  - pi_platform/mcp/server.py
  - openspec/specs/2026-10-05-mcp-server/spec.md
maintenance:
  mode: authored
related:
  - interfaces.skill-distribution
  - interfaces.version-compatibility
  - interfaces.agent-adapter-contract
  - interfaces.plugin-supply-chain
---

# MCP server tool contracts

The MCP server is a thin adapter over the Phase 4
retrieval ports and the Phase 5 orchestration ports. It
exposes the 17 §36 semantic tools plus the documented
extension tool `project.describe_capabilities`; no
additional tool is allowed to shadow a §36 name.

## Read-only tools

Published read tools pin one retrieval generation per request. A compatible
generation stays available during same-checkout catch-up. Results include
`serving_version` and mark stale or partial coverage. A different checkout or
retrieval policy requires a compatible generation before evidence can be served.

| Tool | Purpose |
|---|---|
| `project.search` | Exact, keyword and vector retrieval according to available index coverage. |
| `project.retrieve_context` | Multi-stage retrieval and bounded context assembly. |
| `project.get_entity` | Exact graph lookup and adjacent evidence with available provenance. |
| `project.get_component` | Exact lookup from a component URI. |
| `project.get_requirement` | Exact lookup from a requirement ID, with indexed mentions if no graph entity matches. |
| `project.get_spec` | Graph or accepted OpenSpec source lookup by ID or path. |
| `project.get_architecture` | Cited excerpts from indexed architecture documents. |
| `project.get_dependency` | Evidence-backed Maven coordinate lookup. |
| `project.find_implementation` | Recorded implementation links for a requirement or indexed declarations for a symbol. |
| `project.trace_requirement` | Typed relationships and literal mentions of a requirement, with citations. |
| `project.find_references` | Recorded incoming relationships and indexed mentions of a symbol, optionally scoped by path. |
| `project.get_project_version` | The runtime identity and freshness of the serving generation. |
| `project.get_conflicts` | Recorded contradictory relations, conflicting chunks, and incompatible unconditional numeric pins for the same Python package and scope in one manifest. |
| `project.get_stale_knowledge` | Stale IDs recorded in reconciliation, graph entities or indexed chunks. |
| `project.build_task_context` | Bounded task-context bundle. |
| `project.materialize_knowledge` | Publish reviewed Git files with `staging_id` and approval for that snapshot. |
| `project.refresh_sources` | Queue incremental indexing after verifying the refresh approval. |

Graph and hierarchy stage reports identify adapter failures while retaining
direct retrieval evidence. Published graph queries normalize legacy
`DEPENDSON` to `DEPENDS_ON` and preserve references from cached declarations.


## Dependency research tools — 2026-10-27

The server exposes four additional tools that call the shared
dependency research service:

| Tool | Arguments | Result |
|---|---|---|
| `project.dependency_tree` | `ecosystem` (required), `package`, `environment`, `scopes`, `max_depth`, `max_nodes`, `cursor` | the evidence-backed graph, the why-paths, the effective limits and the truncation state |
| `project.dependency_search` | `ecosystem`, `package_ref`, `query` (required), `limit`, `cursor` | symbol cards with their evidence reference and representation |
| `project.dependency_read` | `evidence_ref`, `artifact`, `member`, `symbol`, `start_line`, `end_line`, `max_bytes` | a bounded excerpt with its line range, digest and representation |
| `project.dependency_acquire` | `ecosystem`, `name`, `version`, `source_id` (required) | the cached artifact, its digest and its members |

`project.get_dependency` keeps its historical Maven argument shape
(`group`, `artifact`, `version`) and now answers from the real
dependency graph: the declared and resolved versions of the
coordinate, the matching instances and the evidence behind them. A
coordinate the graph does not contain is reported as `unavailable`
with the reason. The tool never answers with a placeholder.

A research answer is `{ok, research, status, completeness,
warnings, truncated, cursor}`. A failure is a typed status
(`denied`, `unsupported`, `stale`, `failed`), not an empty success.

The Wiki tools gained two optional arguments for the same workflow:
`project.wiki_read_page` accepts `inputs` and reports the recorded
evidence that is stale, and `project.wiki_write_page` accepts
`expected_revision` (the precondition of a compare-and-write) and
`dependency_notes` (the provenance of the research).

## Related

- [`interfaces.dependency-research`](dependency-research.md)
- [`modules.dependency-research`](../modules/dependency-research.md)

## Write / materialisation tools

Both tools require an `approval_id` issued by
`TrustedApprovalBoundary`. The boundary is HMAC-SHA-256
scoped to action, repository, change_ids and validity
window. The server fails closed when no operator key is
configured.

| Tool | Purpose |
|---|---|
| `project.materialize_knowledge` | Materialise durable changes. |
| `project.refresh_sources` | Trigger hydrate / reconcile cycle. |

## Extension tools

| Tool | Purpose |
|---|---|
| `project.describe_capabilities` | Returns `CapabilityDescriptor` (legacy + nine-dimension block). |

## Typed errors

- `RuntimeNotReadyError` — readiness gate failed.
- `ApprovalRejected` — typed reason from `TrustedApprovalBoundary`.
- `VersionIncompatibleError` — typed reason from the handshake.
- `FilteredEscalationNotSupportedError` — typed reason from the orchestrator.
- `UnknownToolError` — unrecognised tool name.

## Return shape

Every tool returns `{"ok": bool, ...}` so the caller can
branch on success without parsing prose.
## Streamable HTTP contract

`POST /mcp` accepts JSON-RPC requests and responds with JSON. Notifications receive
an empty HTTP 202 response. `GET /mcp` returns 405 because the stateless server does
not offer server-initiated SSE; clients must use Streamable HTTP. Initialize
negotiates a supported version and supplies standard `serverInfo.name/version`.
Both stdlib and SDK registration use `pi_platform/mcp/tool_schemas.py`, including
required `text`, `goal`, entity identifiers and approval arguments. This contract
is exercised by `tests/test_clean_install_regressions.py`, including an optional
official SDK integration test.
