# Documentation map

[Project home](../README.md) · [Wiki index](../.ai/wiki/INDEX.md) · [Structure and ownership](PROJECT_STRUCTURE.md)

## Setup and daily work

- [Embedding throughput and local UI administration](EMBEDDING_PERFORMANCE_AND_LOCAL_UI_ADMIN_DESIGN.md) — design, implementation, measurements and hardware acceptance.

- [Production source recovery](PRODUCTION_SOURCE_RECOVERY.md): strict multilingual decoding, retry suspension, safe stop and offline diagnostics.

- [Git-portable canonical snapshots](GIT_PORTABLE_CANONICAL_SYNC.md): approved production export, cold-clone import, textual vectors and release limits.

- [Production remediation acceptance](PRODUCTION_REMEDIATION_ACCEPTANCE.md): source fixes, actual CPU/iGPU measurements and outstanding release gates.

- [Production indexing recovery](PRODUCTION_INDEXING_RESUME.md): default durable sources, resumable artifacts, batching and release limits.

- [Apply embedding model and device in the UI](UI_EMBEDDING_RUNTIME_CONTROL.md): runtime switching, actual mode, restart persistence and optional API token.

- [Portable deployment runtime repair](PORTABLE_DEPLOYMENT_RUNTIME_REPAIR.md): embedding limits, safe kit upgrades, optional Open WebUI and cache-preserving trade-analyzer recovery.

- [Optional chat and active mode](OPTIONAL_CHAT_AND_EXECUTION_MODE.md) covers LLM connections and effective CPU, GPU, Hybrid and Multi-device status.

- [Container search repair](CONTAINER_SEARCH_REPAIR.md): UI behavior, local document inbox and trade-analyzer upgrade.

- [Quick start](QUICKSTART.md): initialize, install MCP, and validate.
- [Production reconciliation status](PRODUCTION_RECONCILIATION_STATUS.md): executed acceptance evidence and remaining release limits.
- [Managed fast workspace](FAST_WORKSPACE.md): optional local volumes, source exclusions, backup and recovery; platform acceptance limits.
- [Production install](PRODUCTION_INSTALL.md): locked semantic dependencies and production/core container targets.
- [Production license review](PRODUCTION_LICENSE_REVIEW.md): accepted exact closure, retained obligations and wheel-license evidence.
- [Harness commands and MCP lifecycle](HARNESS_COMMANDS.md): setup, Wiki init
  and manual MCP start/stop.
- [Configuration](CONFIGURATION.md): supported settings and client generation.
- [OpenCode compatibility](OPENCODE_COMPATIBILITY.md): selecting a configuration generation.
- [Engineering conventions](conventions/README.md): task-specific design, implementation, testing, and review defaults.
- [Accepted project state ("actual is")](../openspec/CURRENT.md): all current capability requirements.
- [OpenSpec workflow](../openspec/README.md): artifact dependencies and adoption.
- [Skills](SKILLS.md): routing and reusable procedures.
- [Security](SECURITY.md): credentials and project boundaries.
- [Troubleshooting](TROUBLESHOOTING.md): configuration and service diagnostics.

## Optional infrastructure

These services are disabled by default in `.env`. Enable only what this project
needs, then run `make runtime` to regenerate client configs.

- [Web stack](WEB_STACK.md): SearXNG, Crawl4AI, and Playwright.
- [Hermes native setup](HERMES_NATIVE_SETUP.md): client transports and deployment.
- [Hermes remote instructions](HERMES_REMOTE_AGENT_INSTRUCTION.md): worker operating contract.

## Reference

- [Portable deployment architecture](../.ai/wiki/architecture/portable-deployment.md).
- [ADR 0029: Model runtimes and OCI kit](../.ai/wiki/adr/0029-portable-model-runtime-and-oci-kit.md).

- [Project structure](PROJECT_STRUCTURE.md): ownership and dependencies of every file family.
- [Third-party skills](THIRD_PARTY_SKILLS.md) and [licenses](../third_party/licenses/skills).
- [Harness framework adoption](../.ai/wiki/project/harness-framework-adoption.md): which framework files are imported and which are excluded.

## Phase handoffs

- [Phase 2 problem statement and resolution](handoff/phase-2-problem-statement.md)
- [Phase 3 follow-up prompt](handoff/phase-3-prompt.md)

- [Phase 6 implementation prompt and readiness](handoff/phase-6-implementation-prompt.md)

- [Python dependency and library analysis](PYTHON_DEPENDENCY_ANALYSIS.md)
- [Runtime and Python review evidence](RUNTIME_PYTHON_REVIEW.md)

- [Windows native CUDA / Intel Vulkan recovery](../distribution/deployment/WINDOWS_NATIVE_GPU_RECOVERY.md) — offline imports, operator review, diagnostics and physical acceptance.
