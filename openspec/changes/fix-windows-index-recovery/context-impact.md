# Context impact

## Knowledge to create

At implementation, create one Wiki interface reference for launcher reconciliation, sanitized status fields, compatibility and ownership. Link from .ai/wiki/INDEX.md. Keep the diagrams and proposed decisions in this change until verified.

## Knowledge to update

- `architecture.portable-deployment` in .ai/wiki/architecture/portable-deployment.md and distribution/deployment/WINDOWS_NATIVE_GPU_RECOVERY.md for managed start, uncertain Compose state and verified stop.
- `architecture.resumable-indexing` in .ai/wiki/architecture/resumable-indexing.md and docs/PRODUCTION_INDEXING_RESUME.md for cancellation, readiness and retries.
- docs/CONFIGURATION.md, docs/EMBEDDING_PERFORMANCE_AND_LOCAL_UI_ADMIN_DESIGN.md and docs/TROUBLESHOOTING.md for accepted tuning, benchmark results and recovery actions.

## Knowledge to review for staleness

Read openspec/CURRENT.md before adoption. Cross-check recover-windows-native-gpu and ship-portable-oci-deployment for launcher ownership, implement-production-indexing-resume for fencing, implement-git-portable-canonical-sync for evidence reuse and add-managed-fast-workspace for checkout identity. These are active proposals. Merge overlapping deltas once, preserving dated accepted IDs. No current spec or archive edits in planning.

## Affected implementation

D1 touches distribution/deployment/{compose,native-process,setup-windows-accelerator}.ps1 and generated kit acceptance. D2 spans EmbeddingEndpointError, CandidateIndexingError, version_monitor, status serialization and UI. D3 spans _restore_served_target, _refresh_served_target and builder cancellation. D4 spans host_resources, local_pipeline_driver, TreeSitterJavaSubprocess, llama_cpp_embedding_model and multi_endpoint_embedding_model. Exact paths and acceptance tests appear in evidence.md and tasks.md.

## ADR impact

Review .ai/wiki/adr/0026-embedding-profile-identity-and-vector-namespace.md, 0033-resumable-indexing-state.md and 0037-isolated-offline-windows-cuda-runtime.md. Retain their boundaries. Proposed durable decision for D1 is host-owned reconciliation with evidence before retirement. Record a new ADR on adoption with crash tests and recovery limitations, leaving previous decisions intact.

## Acceptance criteria

- [ ] Verify mappings, generated kit, status readers and operator documentation against shipped behavior.
- [ ] Validate stable IDs and links, refresh local context and reconcile active changes before archive.
