## Design

Apply the same persistent source mask policy to discovery and checkout fingerprints. Persist control files in the local runtime volume. Pause the polling monitor using the existing cooperative cancellation path and preserve the published generation; resume by requesting a refresh.

Keep immutable graph generations and share identical shard files by hard link when supported. Keep the existing exact-index delta and content-addressed checkpoint contracts. Checkpoints retain only the active and previous published exact/graph artifacts. Provide explicit offline pruning for older derived artifacts; serving readers can hold older generations, so publication does not delete them. Size the PDF worker pool from CPU and memory admission, with explicit overrides.

The existing Windows recovery change owns process-identity fencing, safe activation, endpoint failure recovery and compatible restore. This change verifies those entry points and adds deployment/API guidance without weakening the ownership checks.
