# 2026-10-11-human-interface-web-ui Specification

## Purpose
Expose the §57 human interface as a stable UI-facing REST surface served by the
core deployment, ship a lightweight no-build frontend that needs no coding
harness and no Node.js runtime, and provide the optional Open WebUI profile
behind a feature flag.

## Requirements

### Requirement: UI API operation set

The platform MUST expose exactly these ten UI API operations (§44.3):

```text
query
retrieve
sources
graph
wiki
project-version
indexing-status
knowledge-status
materialize
agent-delegation
```

The operation set MUST be discoverable at runtime without an LLM.

#### Scenario: capability discovery lists the UI operations

Given the running platform
When a client queries capability discovery
Then the response lists all ten UI operations and their availability.

### Requirement: REST is a replaceable adapter

The REST surface MUST be implemented as an adapter. The domain model MUST NOT
import the REST adapter, and replacing the frontend MUST NOT require changing
core behaviour.

#### Scenario: core imports no HTTP transport

Given the platform core packages
When their import graph is inspected
Then no core package imports the HTTP adapter module.

### Requirement: No coding harness required

Every UI operation MUST work without Claude Code, Codex, OpenCode, Hermes or any
IDE agent. Retrieval plus the context assembler MUST be sufficient for simple
questions.

#### Scenario: UI answers without an external agent

Given a hydrated project and no configured external agent
When the UI issues a query
Then the query completes from retrieval and context assembly alone.

### Requirement: Loopback-only default binding

The HTTP server MUST bind to the loopback interface by default. A non-loopback
bind MUST require an explicit operator opt-in.

#### Scenario: default bind is loopback

Given no bind override is configured
When the server starts
Then it listens on a loopback address only.

### Requirement: Bearer token authentication

When a UI token is configured, browser search, excerpts, source and Wiki browsing, graph exploration, version and readiness SHALL be available without bearer authentication under viewer policy. Viewer search SHALL use local retrieval and viewer status SHALL omit internal diagnostics. Administrative operations and MCP, OpenAI-compatible and A2A calls SHALL require the matching bearer.

#### Scenario: missing token is rejected

Given a configured UI access token
When a privileged request arrives without a bearer token
Then the server returns HTTP 401 and performs no operation.

#### Scenario: viewer opens the workspace

Given a configured UI access token
When an unauthenticated reader opens the browser
Then search and browsing are available and administrator controls appear only after successful authorization.

### Requirement: Policy engine authorisation

Every UI operation MUST be authorised through the central policy engine against a
named action. Unknown actions MUST be denied.

#### Scenario: unknown action is denied

Given a request that maps to no known policy action
When the policy engine decides
Then the decision is DENY and the operation does not execute.

### Requirement: Materialisation remains approval-controlled

`materialize` MUST fail closed. It MUST require a valid approval token issued by
the trusted approval boundary before any canonical knowledge is written, and MUST
write nothing when approval is absent or invalid.

#### Scenario: materialise without approval writes nothing

Given no valid approval token
When a client calls the materialize operation
Then the response is HTTP 403 and no canonical file is written.

### Requirement: Agent delegation is egress-governed

`agent-delegation` MUST obtain an egress decision from the enterprise security
boundary before any outbound call leaves the platform. A DENY decision MUST stop
the delegation.

#### Scenario: denied egress blocks delegation

Given an egress policy that denies the target
When a client requests agent delegation
Then the request is refused and no outbound call is made.

### Requirement: Static frontend without a Node.js runtime

The default frontend MUST be served as static assets by the core deployment and
MUST NOT require Node.js or any frontend build toolchain at runtime.

#### Scenario: static assets are served from the core server

Given the platform is running
When a browser requests the root path
Then the server returns the frontend HTML and its static assets.

### Requirement: Replaceable frontend implementations

A different frontend implementation MUST be able to reuse the same core platform
without core changes.

#### Scenario: alternative frontend uses the same operations

Given an alternative frontend client
When it calls the documented UI API operations
Then it receives the same response contracts as the default frontend.

### Requirement: Optional Open WebUI profile behind a feature flag

The Open WebUI integration MUST be disabled by default, MUST be enabled only by
an explicit feature flag, and MUST be validated against the dependency license
gate before it may ship.

#### Scenario: integration is disabled by default

Given no feature flag is enabled
When the Open WebUI adapter endpoints are requested
Then they are not served.

#### Scenario: license gate must pass before shipping

Given a build that bundles the Open WebUI profile
When the license gate runs
Then the pinned component version must have a recorded SPDX identifier and an
allow or approval verdict.

### Requirement: Minimal OpenAI-compatible shim
When enabled, the shim SHALL expose retrieval-first project answers, supporting deterministic cited evidence without a chat LLM and generated grounded answers only through explicitly saved optional chat configuration. It SHALL accept non-streaming and finite OpenAI-compatible SSE responses with role, content, finish and DONE events. It SHALL NOT expose upload or administration features through the OpenAI surface.

#### Scenario: chat completion maps to the orchestrator
Given the Open WebUI profile is enabled and optional chat is disabled
When a client posts a chat completion request
Then the query orchestrator returns evidence without an external chat-model call.

#### Scenario: Open WebUI requests streaming search
Given a ready published retrieval generation and optional chat disabled
When a client requests stream=true
Then evidence is returned as text/event-stream ending in [DONE], without an upstream LLM request.

### Requirement: Truthful operator feedback
The frontend SHALL display indexing activity, completion and failure; SHALL offer current embedding bindings without retired aliases; SHALL explain optional chat, agent-delegation limitations and approval requirements; SHALL display readable answers, evidence and Wiki text. Source listings SHALL include the published source inventory. Readiness refusals SHALL preserve the underlying diagnostic.

#### Scenario: Search without chat credentials
Given embedding inference and a published index
When the user searches
Then ranked cited evidence is available without chat credentials and source listings describe the published sources.

### Requirement: Optional grounded chat connection
The UI SHALL expose clear optional OpenAI-compatible and Anthropic chat provider settings, server-side save, connection test and disable. Secrets SHALL be redacted and stored only in ignored owner-readable runtime state. Enabling context sharing SHALL require explicit operator opt-in. Query SHALL retrieve first and optionally generate an answer from bounded evidence, respecting egress policy; failures SHALL return evidence with an actionable explanation. Deterministic retrieval SHALL never call chat. The Open WebUI adapter SHALL reuse this behavior.

#### Scenario: Operator enables a local chat model
Given an operator saves an OpenAI-compatible model endpoint with context sharing enabled
When a project question is asked
Then the server sends bounded retrieved evidence to the model and returns its answer with evidence.

#### Scenario: Chat provider fails
Given a configured provider times out or denies access
When a user asks a project question
Then the response preserves retrieved evidence and explains the chat failure without exposing credentials.

### Requirement: Effective embedding execution indicator
The UI SHALL display Active mode separately from the requested Auto/CPU/GPU device. It SHALL report CPU, GPU, Hybrid or Multi-device from actual adapter/deployment evidence and show its source/reason. When evidence is unavailable it SHALL show Unknown rather than guess. A managed GPU primary with a CPU projector SHALL report Hybrid in the primary execution details.

#### Scenario: Auto selects CPU
Given automatic deployment selection chose the CPU profile
And no independent document workers have completed batches
When the UI shows indexing status
Then Active mode is CPU, even when the requested device is Auto.

#### Scenario: GPU backend with CPU projector
Given a managed CUDA or Vulkan profile and a forced CPU projector
And no independent document workers have completed batches
When the UI shows indexing status
Then Active mode is Hybrid with the backend and explanation.

### Requirement: Applied embedding selections
The UI SHALL manage supported embedding bindings and execution devices through an observable apply/index job. An explicit UI selection SHALL persist across serving restarts and take precedence over deployment defaults. Unsupported choices SHALL fail actionably without claiming they were applied. Active mode SHALL represent observed runtime state separately from requested Auto; progress and failure SHALL remain visible.

#### Scenario: Managed CPU to available GPU
- **GIVEN** an upgraded managed runtime with a validated exposed GPU
- **WHEN** the operator applies its GPU device in the UI
- **THEN** the child runtime is reconfigured and health-validated before index publication, and the UI displays the observed GPU/Hybrid result

#### Scenario: Model binding switch
- **GIVEN** a supported Gemma binding choice
- **WHEN** the operator applies it
- **THEN** the existing model factory provisions that binding and publishes its validated index without rewriting canonical knowledge

### Requirement: Clear optional API authentication
The UI SHALL explain that PI_UI_TOKEN protects administrator actions and integrations, and that the matching token unlocks administrator controls. Browser search and browsing SHALL remain available before unlock.

#### Scenario: No operator token
- **GIVEN** PI_UI_TOKEN is unset
- **WHEN** the page loads
- **THEN** it explains no token is required and does not show a credential form

### Requirement: Local administrator admission

When PI_UI_TOKEN is unset or empty, ordinary users SHALL have administrator access on every configured listening interface without a credential or a special browser launch. Browser-origin checks for mutations, explicit restricted roles and operation-specific approvals SHALL remain effective. A configured token SHALL require a valid bearer for administration regardless of the request's address.

#### Scenario: Remote browser without a configured token

- **GIVEN** an application reachable through a non-loopback address and an unset or empty PI_UI_TOKEN
- **WHEN** an ordinary user opens the service URL and saves settings
- **THEN** the UI omits the token form, the status reports administrator access and the same-origin write succeeds

#### Scenario: Windows forwarded browser

- **GIVEN** a browser reaching the application through a forwarded address and no configured token
- **WHEN** the user opens the service URL
- **THEN** administration is available without a credential or launch-specific URL

### Requirement: Independent browser search, chat and export feedback

The primary Search action SHALL request local excerpts. A configured chat provider SHALL be invoked only by an explicit answer request from an authorised browser. Unavailable index-backed searches SHALL explain how to check index readiness. Ready status SHALL show indexed source coverage and the count of indexed curated pages.

An explicit local index update SHALL report the outcome of automatic Git export separately from index success. A successful export SHALL identify the generated snapshot manifest and whether vectors were included. The UI SHALL explain that the operator commits generated files separately. An expired automatic approval SHALL report how to renew it and SHALL avoid generating a new proposal.

#### Scenario: Search while the first index is being built
Given the application is serving its UI and no consistent index is published
When the reader searches project excerpts
Then the UI indicates that search is unavailable and directs the reader to index status.

#### Scenario: Local index update with automatic Git export enabled
Given an authorised operator has enabled automatic Git export
When the update finishes
Then the UI reports the export outcome and whether files changed, independently of index success.

### Requirement: Show the effective document workers separately from Auto

The UI SHALL report Multi-device with the effective worker names when at
least two compatible document workers complete independent batches. The
request selector SHALL continue to show Auto when that policy is requested.
The primary execution label SHALL remain available for queries and media.

#### Scenario: Parallel document workers and primary search

Given Auto has qualified CPU, CUDA and Vulkan document workers
When all three complete independent batches in an indexing job
Then the UI shows Multi-device with CPU, CUDA and Vulkan
And the selected request remains Auto

#### Scenario: One remaining route

Given a document worker outage leaves one effective route
When the status is reported
Then the UI shows the primary execution mode and document fallback detail
