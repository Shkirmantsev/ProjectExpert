# Acceptance and measurement protocol

## Planning baseline · 14 December 2026

Existing code only on Linux bb327c1. Reproduce with `.venv/bin/python -m unittest discover -s tests -p 'test_<suite>.py'` per row. pytest was unavailable. No Windows, physical GPU, injected incident or speedup acceptance is claimed.

| Suite | Passed | Limitation |
|---|---:|---|
| multi_endpoint_embedding_model | 20 | Synthetic scheduling |
| embedding_profile_identity | 10 | No installed vector sample |
| resumable_repository_indexing | 17 | Local fixtures |
| failed_candidate_retry | 4 | Existing policy |
| portable_canonical_sync | 42 | Local fixtures |
| knowledge_sync_ui_workflow | 15 of 16 | HTTP restore test failed before serving at socket creation, PermissionError errno 1. Rerun with loopback available. |

## Next iteration · all V checks pending

| ID | Fault or fixture | Required evidence |
|---|---|---|
| V0 | Capture clean and patched kit separately on Windows | Kit commit and hashes of three scripts, image digest and revision, pinned runtime/model/projector, PS, Rancher, WSL and driver versions, effective limits and backend selection. Record redacted timestamps, route roles, exit codes, manifest validity and current generation. Never collect complete env or proprietary sources. |
| V1 | PS 5.1 and 7, null Path with valid CIM, denied lookup, missing PID, reused PID and wrong root | Stop only verified owned process. Independent container stop succeeds. Report precise reason for unresolved ownership. |
| V2 | Inject Docker failure before creation, after production starts, during optional startup, during rollback and after commit before cleanup | On uncertainty no referenced worker retired. Retry twice converges to one verified plan or explicit blocked state. Test with and without previous plan. Correlate actual daemon events before attributing timeout to pressure. |
| V3 | Docker auto-restart without host process, CPU health 200, then managed start. Separately fail each worker mid-batch. | No stale reuse, no media on text workers, no strict downgrade, valid completed batches retained. From production verify each advertised endpoint. No duplicate child or orphan reference. |
| V4 | Inject refused connection, timeout, 429, 503, 401 and one invalid text file separately and together | Exact category and file counts with completeness 0/1. At fifth transient failure no tight loop. Probe recovery and simultaneous manual retry start one job. Credentials and private paths absent. |
| V5 | Complete, missing, partial and corrupt portable manifests, changed branch, model or dimensions | Zero parse/embedding on complete restore. Partial run processes only invalidated sources and misses. Test raw 768 and profile 512, reject unexpected raw 755 and incompatible stored 755. Compare vector lengths, finite values, norms and query results before and after round trip. No full export for unchanged data. |
| V6 | Pause a builder at source commit, batch completion and publication. Request restore twice, then cancel refresh or allow completion. | Visible wait and owner within one status poll. No lost commit, stale publication or concurrent writer. Restart recovers checkpoint. Verify old reader and new query handle. |
| V7 | Generated Java crash fixture and injected worker signal, plus normal control | Verify dependency versions, bounded failure, one degraded source per input, stable re-run and continued indexing. Record inability to reproduce separately from injected coverage. |
| V8 | Markerless Iris Xe plus MX550, reversed ordinals, discrete Intel/AMD, software and duplicated devices | Verify identity and parity before qualification. Inspect actual process arguments for unset, valid, excessive and invalid settings. Confirm 90% ceiling and no double allocation. |
| V9 | Interleave slow PDF, unknown and large sources with small text. Repeat under constrained and unknown memory. | Track wait, peak RSS, pending count and ordered output. Zero OOM, starvation, lost or duplicate sources. Repeat after interruption. |
| V10 | Mixed text and image cache misses under concurrent query load | Record completed batches by route, image preparation/encoder/request timing, slots, context, memory and query latency. Require equivalent ordering, quality and no OOM. Reject regressions. |
| V11 | Export kit, install fresh, upgrade locally customized kit, then roll back in an isolated copy | Compare applied settings, agent-visible status, identical source accounting, previous-generation search and checksums of unchanged portable shards. No hand edits after export. |

## Benchmark for the 3× objective

Use disposable clones on the same PC. Fix source snapshot and policies, model hashes, power mode, background load and WSL settings. Preserve the reported 16 logical CPUs, 8704 MB WSL setting, 90% ceiling, one PDF worker and MX550 2 GiB as the first comparison. Verify actual corpus totals, do not assume the reported 14,117 sources, 102,727 embedding items and 4,973 images remain constant.

1. Compare clean reference, patched reference and candidate independently. Change one factor per trial. Use a warm-up then at least three alternating paired trials per case with identical initial caches. Record all times and medians. Keep failures in the report.
2. Separate cold build, complete restore, unchanged refresh, deterministic 1% edit/add/delete delta and interrupted resume. Compare CPU only, primary only and qualified mixed text routes. For media compare one slot, overlapped preparation and two slots only if memory permits.
3. Measure monotonic wall time from job admission to published query-ready generation. Record launcher time separately. Sample CPU normalized by logical capacity, cgroup memory, private/shared GPU memory and worker utilization every second. Record stage spans, queue waits, cache hits, sources/s, text items/s, images/s and query p95 on a fixed query set. Never sum overlapping spans as wall time.
4. Calculate median reference seconds divided by median candidate seconds per equivalent case. Report 3× only for a ratio ≥3.00 with matching source coverage, no extra degraded/failed items, valid vectors and passing existing retrieval parity gates. Report restore savings separately. If serial work exceeds one third of baseline time, accelerating only the remaining work cannot meet 3×. Prioritize measured wall-time contributors.

## Planning gates

- PASS · openspec status --change fix-windows-index-recovery reported 5/5 artifacts. Strict validation passed for this change and python harness.py openspec-check passed all 100 items.
- FAIL · python harness.py check stopped at tests.test_clean_install_regressions.test_protocol_and_schemas_over_real_http when creating the server socket (PermissionError errno 1). Subsequent harness stages did not run. Rerun with loopback available, including the separate HTTP restore test above.
- NOT RUN · Windows PowerShell, live PC diagnostics, fault injection, hardware benchmarks and release acceptance. No implementation tasks completed.

## Implementation evidence

- PASS · Focused Linux run exercised 145 tests, with 138 passes and seven
  conditional skips. The eight modules covered endpoint retries, document
  routing, embedding runtime contracts, Gemma and profile identity,
  resumable indexing, portable sync and deployment exports.
- PASS · Follow-up run of 13 endpoint and runtime contract tests after adding
  the 755-value rejection fixture. The unexpected response is rejected as an
  endpoint protocol error and is ineligible for automatic retry.
- PASS · Strict OpenSpec validation (100 items), Wiki validation (138
  documents), JavaScript syntax check and Git whitespace checks.
- FAIL · The full harness and focused HTTP restore integration test each
  reached socket creation and failed with PermissionError errno 1. The
  remaining focused UI tests passed.
- NOT RUN · PowerShell fixture execution, Windows daemon and reboot fault
  injection, direct kit upgrade and rollback, physical vector sampling,
  Java native crash reproduction, and the same-workload throughput benchmark.
- HISTORICAL · Before the 15 December review, pending activation preserved processes. Full prior
  and candidate consumer inventory, bounded Compose inspection and automated
  rollback were absent. Optional worker validation uses container health.
  Global resource admission, PDF scheduling and media slot optimization still
  require measurements and implementation. Leave the change active.

## Continuation and Windows runner gates

- PASS · 97 focused tests passed with five skips across PDF worker,
  checkpoint, scheduling, endpoint, deployment and Compose suites. Tests
  covered ordered parse completion, two primary media requests in flight,
  isolated Java worker error, bounded PDF reuse and a second-source PDF crash.
- PASS · OpenSpec validated all 100 items. Wiki and JavaScript syntax validated.
- FAIL · The full harness still stops at the real HTTP fixture because
  loopback socket creation returns permission denied.
- PENDING CI · The shared Windows acceptance script includes slot settings,
  the shared optional worker thread ceiling and partial-start compensation.
  The asset verification and publication workflows run it under Windows
  PowerShell 5.1 and PowerShell 7. These edits have not run in GitHub CI.
- PENDING WORK PC · Complete the V0–V11 checks on the actual exported kit and
  matched image. Use the existing hardware without host-local patches.

### Work-PC release sequence

1. Preserve the current kit and its settings for rollback. Record exact kit,
   image and model identities. Compare the three previously patched scripts
   with the exported kit. Preserve existing volumes and saved index data.
2. Run the default one-slot kit. Verify restore, zero-miss refresh and
   checkpoint resume. In a separate test deployment, exercise reboot,
   refused native endpoint, unavailable optional worker and interrupted
   Compose. Confirm process ownership, active container IDs and retained
   published results.
3. For equivalent cold workloads, baseline the exported kit with
   `PI_NATIVE_PARALLEL=1` and `PI_PDF_WORKER_REUSE=0`. Change one setting
   at a time. Use managed stop/start after each slot change. Verify the
   request count, vector parity, query p95, peak VRAM/shared memory and RSS.
   Revert either experiment if it fails or gives no benefit.
4. Capture the original generated Java crash or a sanitized reproducer.
   Record the subprocess signal and dependency versions. The injected
   fixture proves isolation and continued processing only.
5. Record results in this file. Perform the upgrade and rollback check.
   Adopt the verified deltas and update CURRENT through the OpenSpec
   workflow after successful acceptance.

- PASS · All 52 portable-sync and embedding-profile compatibility tests passed.

## Review follow-up · 15 December 2026

This section supersedes earlier readiness notes. The prior Docker doubles
did not return valid running production IDs, simulate route failures or
cover the revised rollback order. Earlier Python passes did not test those
Windows contracts.

| Check | Result | Scope |
|---|---|---|
| Focused Linux regression run | 141 passed | Retry, job escalation, parallel parse accounting, PDF child exit, semantic index resume, HTTP batching doubles, route probe, device dispatch and admin routes |
| Broader deployment and retrieval run | 71 passed, 6 skipped, 1 error | The exported frontend HTTP fixture could not create a socket. This run overlaps the focused run. |
| Knowledge sync UI workflow | 15 passed, 1 error | The real restore HTTP server could not create a socket. |
| Full harness | Stopped | Configuration, session, Wiki and 100 OpenSpec checks passed. The clean-install HTTP protocol test stopped at socket creation with errno 1. Later stages did not run. |
| Static checks | Passed | JavaScript syntax, workflow YAML parsing and git diff whitespace |
| Windows CI and V0–V11 hardware acceptance | Not run | No Windows shell, daemon, exported work-PC installation or GPU access here. No performance target has been demonstrated. |

Reproduce the focused run from the project root with the project environment active.

```sh
python -m unittest tests.test_failed_candidate_retry tests.test_multi_endpoint_embedding_model tests.test_resumable_repository_indexing tests.test_pdf_process_sources tests.test_embedding_runtime_contracts tests.test_embedding_batching tests.test_retrieval_admin_routes tests.test_semantic_index_service tests.test_managed_document_pool tests.test_deployment_runtime_repair.DeploymentRuntimeRepairTests.test_windows_route_probe_checks_primary_and_worker_identity
```

The Windows software gate runs scripts/test_windows_acceptance.ps1 in
Windows PowerShell 5.1 and PowerShell 7. Check two consecutive compensated
starts, preservation of a prior pool, cleanup after restoration, failed
cleanup marker retention, CUDA-to-CPU retry, unreachable Vulkan exclusion,
CIM denial and rounding, and saved two-slot rendering. The workspace-agent
workflow separately exercises native process ownership and interruption
of a real child wait. Include tests/windows_index_recovery.ps1 in the
reviewed changeset. A green fixture run still requires live Docker fault
injection. Follow the [work-PC guide](../../../distribution/deployment/WINDOWS_NATIVE_GPU_RECOVERY.md)
for backend counters and the V0–V11 table above for acceptance.
