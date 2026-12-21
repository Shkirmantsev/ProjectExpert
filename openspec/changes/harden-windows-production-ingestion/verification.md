# Windows migration verification

The incident report described an older deployment revision. The working branch
already had process-ownership, route validation, typed endpoint failures, and
restore preemption changes under [fix-windows-index-recovery](../fix-windows-index-recovery/verification.md).

| Report problem | Repository result | Installed acceptance still needed |
| --- | --- | --- |
| 20 | PDF workers and threads default to resource-based admission. Small reusable groups bypass worker startup. The UI shows the admitted PDF workers. The Java fallback still isolates parser crashes. | Profile the real corpus and reproduce the generated-Java failures. |
| 21, 32 | Explicit restore shows whether it is waiting and can yield active indexing. A Linux fixture restores a managed mirror without a Git directory and adds zero vectors. | Restore the saved work-PC snapshot from the current deployment kit. |
| 22–23 | Existing launcher validates ownership, has a CIM executable path fallback, and qualifies a markerless Iris Xe against the Windows device inventory. | Verify stop/start and integrated Vulkan on the actual device. |
| 24, 26–27 | Windows derives optional worker threads from host capacity and honors an explicit capped request. Images can use the configured slots on the primary; text-only workers are not eligible. | Measure document throughput and the memory effect of a second slot. |
| 25 | Existing code distinguishes embedding endpoint outages from input errors and probes for recovery. | Reboot or interrupt the native route and verify recovery on the installed stack. |
| 28 | Idempotent detached startup retries Hyper-V backend failures twice. Existing reconciliation preserves workers when container state cannot be established. | Run the Windows launcher fixture and reproduce the engine timeout on the work PC. |
| 29 | Source and vector reuse, graph hard links, filtered incremental checkpoints, and offline artifact pruning reduce repeated writes. A changed exact index still needs a standalone candidate. | Measure real disk deltas and WSL virtual disk allocation. |
| 30 | Windows cold selection requires a 15% latency lead over CPU before promoting a GPU to primary. Existing startup skips benchmarking against a running application. | Compare successive cold starts under comparable load. |
| 31 | Log masks are editable locally and affect both discovery and content fingerprints. A mirror generation changed only by an excluded log does not trigger indexing. | Check effective settings in the upgraded work-PC kit. |

Tests cover administrator authorization, pause and restart persistence, editable
exclusions, checkpoint and prune reachability, native PDF text fallback, and MCP
source/page provenance. Work-PC Hyper-V, GPU memory, and Postman Desktop are
physical acceptance steps.
