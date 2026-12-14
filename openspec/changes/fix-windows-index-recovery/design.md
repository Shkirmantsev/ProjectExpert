# Windows recovery design · proposed

## Current state

The deployment has two independent lifecycles. The launcher owns native processes. Docker restarts application services independently. A persisted plan records intent and can outlive both. The monitor serializes refresh and restore, while the builder owns durable source commits. Keep those ownership boundaries.

## Proposed design

### D1 · Reconcile the deployment before retiring workers (22, 25, 28)

```mermaid
flowchart TD
    A["Start or retry"] --> B["Inspect project and owned workers"]
    B --> C{"Docker state known?"}
    C -->|No| D["Preserve identities and report pending"]
    C -->|Yes| E["Prepare candidate and verify routes"]
    E --> F{"Primary reachable?"}
    F -->|No| G["Retain verified prior plan or block"]
    F -->|Yes| H["Remove unavailable optional routes"]
    H --> I["Apply Compose and inspect actual consumers"]
    I -->|Uncertain| D
    I -->|Verified| J["Commit plan and retire detached workers"]
    I -->|Failed| G
```

- Serialize start, stop and repair per installation. Before side effects write an atomic, versioned pending record alongside plan.json under accelerator state. Keep prior plan intact. Record operation ID, project, phase, candidate/prior route aliases and ownership references. No credentials, environment dumps or document data. Use atomic replacement on the same volume. On interruption inspect reality before replaying a phase.
- In `compose.ps1` replace unconditional reuse at 401–418 with checks of process identity, model/profile, selected device and reachability. Start an absent owned worker from verified assets only if its port is free. Never adopt an unknown listener. Validate optional workers before rendering final pool variables. If an already-created service received stale environment, recreate only affected consumers and recheck. Keep strict requests strict.
- Host smoke alone misses container DNS and networking. Use an existing deployment network and image for bounded route probes or a production bootstrap check before enabling indexing. Separate service startup from complete-index readiness to avoid circular waits. Require authenticated route health and capability evidence. Do not generate test vectors during strict restore or zero-miss refresh. Defer performance qualification to real cache misses.
- On transport timeout retry read-only inspection after 2, 5 and 10 seconds with per-call deadlines. Inspect project labels, actual consumer generation and routes including stopped restartable consumers. Do not repeat mutating commands blindly. If unknown, preserve both ownership sets, exit nonzero and display pending repair. On known partial failure reapply a verified prior configuration or stop only newly introduced consumers. Recheck references before any cleanup, including previous-plan rollback and finally. Commit only after consumers agree. Repeated start must converge without duplicate processes.
- In `native-process.ps1` classify missing process, denied path, stale PID, invalid record and root mismatch separately. If Path is unavailable try bounded CIM lookup by PID, compare canonical path to saved executable under verified roots, compare exact creation time against live process and recheck before stop. Fail closed on ambiguity. Preserve evidence for cleanup. Container shutdown can proceed separately. No scheduled task or Docker socket in production.

### D2 · Separate dependency health from source policy (25)

Application bootstrap, before first uncached request and after a transport failure, checks the relevant route from the application network. It may quarantine routes and request host repair through operator status only. Host process creation remains the launcher's responsibility. Docker-only reboot can leave the service waiting for managed start.

| Operation | Eligible fallback | If none |
|---|---|---|
| Text batch | Already qualified, profile-identical healthy document route or validated emergency endpoint | Suspend unfinished batch |
| Image, audio, video | Verified primary with corresponding projector capability | Suspend affected work |
| Query | Existing compatible primary | Report query unavailable separately from stored generation |

Propagate a typed dependency failure from adapter through repository_indexing to version_monitor. Preserve existing source categories. Extend retry metadata and authorized job response with optional `kind, operation, routeAlias, reason, attempt, retryAt, action, generation`. Whitelist values, omit payload, paths, URLs and exception bodies. Drive UI from the same fields. A refused connection adds zero file errors. PI_INDEX_REQUIRE_COMPLETE=0 still cannot publish missing mandatory vectors.

Retain bounded retry for transport, throttling and temporary server failures. After attempt five suspend the build, show repair action and perform at most one cheap health probe per minute while active. Authentication, profile mismatch and invalid configuration require correction before retry. A healthy transition or explicit retry coalesces under the monitor lock into one refresh after rechecking checkout, generation and route. Ignore stale signals. Keep the prior published handle under existing readiness policy.

### D3 · Restore arbitration and data integrity (20, 21)

```mermaid
flowchart TD
    A["Restore request"] --> B{"Refresh owns monitor?"}
    B -->|Yes| C["Show waiting and owner stage"]
    C -->|Confirmed interrupt| D["Signal cooperative cancellation"]
    C -->|Normal completion| E["Acquire monitor and recheck checkout"]
    D --> F["Drain work and release builder fence"]
    F --> E
    B -->|No| E
    E --> G{"Manifest and profile compatible?"}
    G -->|Complete| H["Verify and publish once"]
    G -->|Partial| I["Keep verified evidence and reconcile delta"]
    G -->|Invalid| J["Preserve generation and explain refusal"]
```

Deduplicate requests by target and checkout. Register intent outside _tick_lock, prevent new polling from overtaking a waiter, release request lock before waiting. Use the existing cancellation signal between source commits and embedding batches. Never steal the OS lock or interrupt an atomic publication. Show delayed cancellation while a non-interruptible operation drains. On restart discard stale cancellation and revalidate durable state.

In _refresh_served_target report same-checkout, legacy engine, absent manifest, rejected profile, corrupt evidence, complete import or partial catch-up. Reject mismatched model, pooling, role, dimensions, checksum or source identity before reuse. An explicit incompatible restore returns requiresReindex without launching an implicit full rebuild. Cold automatic fallback follows existing policy with a visible reason. Publish only through the existing fenced writer. Preserve portable JSON, SQLite state and previous generation. Reuse unchanged shards and never force a full export for route repair.

### D4 · Device qualification and throughput (20, 23, 24, 26, 27)

1. Parse both probe streams into ordinal, name and available identifiers. Correlate with trusted local adapter inventory and integrated type using stable device IDs when available. Accept markerless Iris Xe only when uniquely corroborated. Reject ambiguous discrete matches, software adapters and duplicate CUDA hardware. Preserve explicit selection. Require existing parity and repeated speed qualification before reporting participation.
2. Resolve `PI_EMBED_POOL_THREADS` and proposed `PI_NATIVE_PARALLEL` once for both launcher paths. Preserve existing defaults when unset, reject malformed values and disclose any safety cap. Account for native primary, pool threads, parser tokens, CPU projector and shared iGPU memory separately from WSL headroom. Reserve query capacity. Do not apply 12 threads independently to every worker. For 16 CPUs at 90%, start with 14 one-thread equivalents across simultaneous CPU-heavy tasks. Reduce admissions when memory limits bind.
3. Instrument queue, reservation, execution and commit times by resolved family. Test completion-based collection with a bounded reorder window and deterministic commits against FIFO. Fit estimates from peak RSS samples before admitting additional families. Unknown memory, oversized input and PDF remain exclusive until a safe bound is demonstrated. Evaluate PDF model reuse in one isolated worker with reset on crash or RSS growth. Avoid a second unbounded lane.
4. Isolate Java failures using synthetic generated classes and the shipped grammar. Minimize by varying nesting, size and declaration count. Compare worker versions one variable at a time. Preserve process isolation, source hash, degraded searchability and bounded retry by parser version. No blanket exclusions.
5. For media first overlap bounded CPU preparation with one primary request. Then test two outstanding independent requests only on a verified two-slot primary. Preserve per-slot context, ordered result association, cache identity, query latency and cancellation. Measure encoder and inference separately where observable. Fall back to one slot on pressure. More slots alone do not create client concurrency.

**Deferred alternative.** A media pool would require projector-bearing workers, per-modality quality and memory probes, duplicate-device rejection, bounded queues and unfinished-item failover. It conflicts with the accepted primary-media scenario. Require a separate modified requirement and ADR before dispatching any media off-primary. A persistent host supervisor would improve unattended reboot recovery but adds installation, permissions and lifecycle obligations. Reconciliation on managed start is the first release boundary.

## Compatibility and rollback

Deploy tolerant status readers first, then matched kit and image. Read legacy plan v2 and retry records without inferring route health. Treat unknown future pending versions as manual reconciliation. Keep new operation metadata separate. Do not overlap old and new launchers. For rollback quiesce jobs, resolve pending ownership with the new launcher, restore prior kit/image and verified settings, disable experimental concurrency, verify prior generation and resume compatible checkpoints. Preserve local overrides separately before kit upgrade. No database contraction, volume reset or automatic hardware changes.

## Implementation decisions for work-PC acceptance

- D1 records running production IDs, verifies route variables and checks
  the pinned model and text capability on every route before committing
  the matching consumer ID. Failed optional preflight removes that route. Read-only Docker inspections have a
  client deadline and limited retries. A known daemon permits
  restoring the old primary and its verified pool before retiring workers.
  A non-strict first container CUDA activation can retry on CPU.
  First-start compensation checks the observed ID set again and stops only
  the new production service. Unknown state retains native workers.
- D4 honors the supported `PI_NATIVE_PARALLEL=2` workaround only for the
  managed Windows native primary. The launcher doubles total context,
  records effective slots, and passes the slot count to production after
  setup. The adapter sends singleton requests in pairs, within one primary
  and with stable result ordering. Opt-in remains manual. Memory fit,
  retrieval quality and query latency require work-PC measurements.
- Optional CPU and native Vulkan text workers share a host-derived thread
  ceiling in Auto when CUDA is present. The parser's cgroup admission and
  primary native runtime remain separate. This cannot guarantee total
  Windows/WSL CPU utilization.
- Completed regular parse jobs release reservations immediately within a
  two-times-worker reorder window. Exclusive admission still drains pending
  parsers. `PI_PDF_WORKER_REUSE=1` keeps a converter in one child for at
  most two sources with separate spools, deadlines and commits. Leave reuse
  opt-in pending RSS and throughput measurements.
- Java workers retain process isolation. A verified bundled version probe
  remains valid across a file-specific crash. Every successful response
  still validates its version and binding. There is no dependency change
  based solely on a reported signal.

### Review decisions, 15 December 2026

- D2 retains the endpoint reason, retry policy and recovery probe when the
  last worker fails. On restart a suspended transient endpoint gets one
  new attempt to rebuild its in-memory probe. Permanent failures stay blocked.
- D3 treats interrupt as an escalation of the same target's restore job.
  The builder checks cancellation between embedding batches, including
  capacity retries. An in-flight request may finish. Completed vectors stay
  reusable. Interruption neither publishes the candidate nor consumes a
  source retry. Fatal parse reports stop admission and drain submitted work.
- D4 partitions mixed document windows by modality and restores input order.
  Only qualified text traffic may use the pool. The primary owns media.
  The job status file records completed text inputs by backend. Repeated
  requests count again, so these counts cannot establish unique coverage.
