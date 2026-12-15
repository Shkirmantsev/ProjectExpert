# Implementation and acceptance checklist

Tasks remain open until their verification criteria pass. See [verification](verification.md) for completed checks and remaining Windows tests.

## 0 · Establish baseline

- [ ] 0.1 Capture V0 and record reproducible sanitized fixtures for 20–28. Check target revision against local source and shipped image before applying line references. Reconcile overlapping changes listed in context-impact.md.
- [ ] 0.2 Add failure injection for refused primary, Created optional worker, timeout before/after container creation and ambiguous identity. Add fixture counters for file failures, embeddings, commits and published generation. Verify legacy status/plan readers.

## 1 · P0 Preserve ownership and publication

- [ ] 1.1 Implement D1 identity classification and independent shutdown. Extend tests/windows_native_process_ownership.ps1 and tests/windows_workspace_stop.ps1. Pass V1 before adding automatic retirement.
- [ ] 1.2 Implement pending operation, per-kit exclusion and reference-aware cleanup across replacement, fallback and finally in compose.ps1. Exercise every phase boundary twice in tests/windows_deployment_runtime.ps1. Pass V2.
- [ ] 1.3 Revalidate running-plan reuse, qualify reachability and prune optional routes before activation. Extend tests/windows_native_routing.ps1 and tests/test_multi_endpoint_embedding_model.py. Pass V3 with strict and Auto modes.
- [ ] 1.4 Implement D2 typed errors, additive retry state, authorized UI and single recovery trigger. Extend tests/test_failed_candidate_retry.py with transport, auth, invalid profile and genuine file errors. Pass V4 with both completeness settings.

## 2 · P1 Restore before rebuilding

- [ ] 2.1 After 1.4, add cold decision reporting and profile checks in CLI bootstrap. Extend tests/test_portable_canonical_sync.py and tests/test_embedding_profile_identity.py. Pass V5 before enabling interrupted restore.
- [ ] 2.2 Implement D3 queue and cooperative interruption, test against concurrent refresh, checkout change and crash with tests/test_knowledge_sync_ui_workflow.py and tests/test_resumable_repository_indexing.py. Pass V6.

## 3 · P2 Measure and optimize

- [ ] 3.1 After baseline, add stage spans and sanitized outcome accounting. Reproduce Java failure independently. Pass V7 before changing parser dependencies.
- [ ] 3.2 After 1.3 and 3.1, implement markerless matching, bounded overrides and effective settings in launcher and exported kit. Pass V8.
- [ ] 3.3 After 2.2 and 3.1, compare FIFO and bounded completion collection, PDF reuse and family estimates separately. Retain only demonstrated improvements with V9 safety proof.
- [ ] 3.4 After 3.2, benchmark primary preparation and optional two-slot mode separately. Keep one slot by default pending V10. Do not implement cross-device media here.

## 4 · Release evidence

- [ ] 4.1 Run V11 on a clean export and upgraded patched kit. Review diffs for unintended credentials, cache changes and unrelated edits. Record matched release identifiers, benchmark results and unresolved blockers.
- [ ] 4.2 Complete context-impact.md, run focused suites, OpenSpec strict validation and python harness.py check. Record PASS, FAIL and NOT RUN separately. Adopt only verified deltas through normal review and archive, then reconcile CURRENT and checkpoint.

## Implementation checkpoint

- 1.1–1.3 have launcher code for ownership fallback, independent shutdown,
  bounded inspection, consumer verification, optional worker health and
  compensation. Windows launcher acceptance remains pending.
- 1.4 has typed endpoint reasons, retry state and bounded recovery probing.
  Physical route outage and restart acceptance remain pending.
- 2.1–2.2 have cold restore decisions, authorized wait/interrupt and profile
  regression coverage. Installed-manifest replay and HTTP acceptance remain
  pending.
- 3.1–3.3 have parser timing, injected Java crash coverage, markerless Iris Xe
  qualification, bounded optional thread allocation, ordered completion with
  bounded reordering, and opt-in PDF converter reuse. Reproduce the original
  Java crash and measure CPU, memory and PDF timings on the work PC.
- 3.4 has opt-in two-slot launch and bounded primary-only media requests with
  a concurrency fixture. Work-PC V10 determines whether to keep the setting.
- Section 4 remains the release gate. The source change is ready for Windows
  fixture and hardware acceptance. Keep the change active until those checks
  pass and the verified requirements are adopted.
