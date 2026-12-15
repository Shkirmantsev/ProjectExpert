# Host ownership during incomplete activation

Status: Implemented in source, pending Windows acceptance and adoption.

Native processes belong to the launcher. Docker can apply a Compose command
partially. The launcher's per-kit lock spans activation and compensation.
Before applying a plan it records production container IDs in a versioned
pending record. Successful activation requires a single matching consumer,
matching route variables and a successful model identity and modality
check from production for the primary and every advertised worker. Each
check uses the configured authentication mode and production user. The committed plan records the consumer ID.

When activation fails and inspection is inconclusive, native processes and
ownership records remain available. When inspection confirms a failed
first activation, the launcher rechecks the ID set and stops only the new
production service. A non-strict first start can retry a failed container CUDA activation
on CPU. A failed replacement restores the prior primary and reachable
members of its pool. It reports failure even after a successful rollback.
Only then may it stop workers absent from the restored plan. The optional
worker marker survives failed cleanup. A stopped service is excluded from
the next running consumer inventory.

A competing managed stop signals the waiting launcher and waits up to 60
seconds for the same lock. Only the Docker client wait is interrupted.
Daemon state remains unknown until inspection or managed shutdown.
Managed stop removes containers before checking native ownership. Read-only
commands can inspect a saved plan during the wait.

The pending record has no credentials. It does not represent every external
consumer of an operator-owned runtime. External runtimes remain
operator-owned. Adopt this decision after the Windows fault-injection,
restart and upgrade acceptance checks pass.
