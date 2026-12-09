## MODIFIED Requirements

### Requirement: MCP retrieval tools fail closed during refresh

MCP retrieval tools SHALL serve a compatible published generation with its
actual freshness during a same-checkout refresh. An unavailable or incompatible
generation SHALL return a structured readiness error. Evidence from a different
checkout or revoked policy SHALL NOT be served.

#### Scenario: a compatible published generation is refreshing

- **WHEN** a refresh is processing a delta for the same checkout and retrieval policy
- **THEN** semantic and exact project evidence remain available with their serving generation

#### Scenario: kb_search returns refreshing during reconciliation

- **WHEN** a client requests knowledge after switching the checkout and before compatible evidence is published
- **THEN** the server returns a readiness error

## ADDED Requirements

### Requirement: Compatible knowledge stays available during catch-up

The server SHALL serve its compatible published generation during same-checkout updates and SHALL identify incomplete restored coverage. It SHALL refuse reads across incompatible checkout or policy boundaries.

#### Scenario: Portable snapshot omits sources or vectors

- **WHEN** a clean serving process opens a verified partial portable snapshot
- **THEN** compatible imported text is searchable while the missing sources and vectors are reconciled
- **AND** compatible saved vectors are reused

### Requirement: Evidence-backed semantic tools

Exact MCP results SHALL identify their published generation and distinguish explicit graph edges, indexed declarations, and literal mentions. Conflict and staleness tools SHALL report recorded evidence within their covered scope.

#### Scenario: Literal mention of a requirement

- **WHEN** indexed code mentions a requirement without an implementation edge
- **THEN** tracing reports a literal mention with a citation and does not claim that it implements the requirement

### Requirement: Approved operations perform their declared action

A scoped approval for a reviewed export SHALL authorize publication only
for that staged snapshot. An approved source refresh SHALL queue incremental
reconciliation. Neither operation SHALL report success solely for validating
an approval token.

#### Scenario: Approval is scoped to a different operation

- **WHEN** a publisher receives a refresh approval
- **THEN** it refuses the request and leaves Git files unchanged

### Requirement: Conflicts from incompatible declared Python pins are cited

The MCP conflict report SHALL report incompatible unconditional exact numeric
pins for the same package and scope in one indexed Python manifest with
evidence for both declarations. Equivalent pins and pins guarded by environment
markers SHALL NOT be classified as conflicts by this rule.

#### Scenario: Two requirements declare incompatible exact pins

- **WHEN** one manifest requires two different exact versions of the same package in the same scope
- **THEN** `project.get_conflicts` reports both declarations and cites the manifest
