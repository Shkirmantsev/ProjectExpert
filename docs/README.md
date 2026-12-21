# Documentation map

[Project home](../README.md) · [Product Wiki](../.ai/wiki/INDEX.md) · [OpenSpec](../openspec/CURRENT.md)

## Setup and daily work

- [Product MCP skills and workflows](USER_GUIDE.md#mcp-for-coding-assistants) cover Wiki maintenance, project research, and skill improvement.

- [Embedding throughput and local UI administration](EMBEDDING_PERFORMANCE_AND_LOCAL_UI_ADMIN_DESIGN.md) — design, implementation, measurements and hardware acceptance.

- [Production source recovery](PRODUCTION_SOURCE_RECOVERY.md): strict multilingual decoding, retry suspension, safe stop and offline diagnostics.

- [Git-portable canonical snapshots](GIT_PORTABLE_CANONICAL_SYNC.md): approved production export, cold-clone import, textual vectors and release limits.

- [Production remediation acceptance](PRODUCTION_REMEDIATION_ACCEPTANCE.md): source fixes, actual CPU/iGPU measurements and outstanding release gates.

- [Production indexing recovery](PRODUCTION_INDEXING_RESUME.md): default durable sources, resumable artifacts, batching and release limits.

- [Apply embedding model and device in the UI](UI_EMBEDDING_RUNTIME_CONTROL.md): runtime switching, actual mode, restart persistence and optional API token.

- [Portable deployment runtime repair](PORTABLE_DEPLOYMENT_RUNTIME_REPAIR.md): embedding limits, safe kit upgrades, optional Open WebUI and cache-preserving trade-analyzer recovery.

- [Optional chat and active mode](OPTIONAL_CHAT_AND_EXECUTION_MODE.md) covers LLM connections and effective CPU, GPU, Hybrid and Multi-device status.

- [Container search repair](CONTAINER_SEARCH_REPAIR.md): UI behavior, local document inbox and trade-analyzer upgrade.

- [Production reconciliation status](PRODUCTION_RECONCILIATION_STATUS.md): executed acceptance evidence and remaining release limits.
- [Managed fast workspace](FAST_WORKSPACE.md): optional local volumes, source exclusions, backup and recovery; platform acceptance limits.
- [Production install](PRODUCTION_INSTALL.md): locked semantic dependencies and production/core container targets.
- [Production license review](PRODUCTION_LICENSE_REVIEW.md): accepted exact closure, retained obligations and wheel-license evidence.
- [Licenses and attribution](THIRD_PARTY_LICENSES.md) for ProjectExpert, the MCP skills, and bundled dependencies.
- [Engineering conventions](conventions/README.md): task-specific design, implementation, testing, and review defaults.
- [Accepted project state ("actual is")](../openspec/CURRENT.md): all current capability requirements.
- [OpenSpec workflow](../openspec/README.md): artifact dependencies and adoption.

## Reference

- [Portable deployment architecture](../.ai/wiki/architecture/portable-deployment.md).
- [ADR 0029: Model runtimes and OCI kit](../.ai/wiki/adr/0029-portable-model-runtime-and-oci-kit.md).


- [Python dependency and library analysis](PYTHON_DEPENDENCY_ANALYSIS.md)
- [Runtime and Python review evidence](RUNTIME_PYTHON_REVIEW.md)

- [Windows native CUDA / Intel Vulkan recovery](../distribution/deployment/WINDOWS_NATIVE_GPU_RECOVERY.md) — offline imports, operator review, diagnostics and physical acceptance.
