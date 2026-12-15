# Tasks

- [x] 1. Inspect actual baseline, trace mount/cache/publication integration and review design.
- [x] 2. Implement secure portable incremental transport/import and recovery tests.
- [x] 3. Integrate storage overlay, helper packaging and host lifecycle without changing accelerator policy.
- [x] 4. Integrate publication lease, host VCS identity and additive source/index status.
- [x] 5. Implement coordinated checkpoints, verified host export and inactive restore with failure tests.
- [x] 6. Run security, recovery, 30k-file/performance and existing regression checks.
- [x] 7. Update Wiki/ADR and platform evidence, run python harness.py check; keep unverified acceptance open.

- [ ] 8. Release acceptance on native Windows Docker Desktop/Rancher, reboot/power-loss and actual GPU hardware; promote auto only after measured acceptance.

## Migration stabilization

- [x] Bound scheduled generation probes and persist the verified backup cadence.
- [x] Default retention to one and read/hash each candidate once when pruning.
- [x] Allow stop to cancel the scheduled backup before verified publication.
- [ ] Certify actual Rancher timeout/stop and recovery on Windows.
- [ ] Implement and measure incremental backups and restart cleanup.
