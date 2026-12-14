# Recover Windows indexing across host and container restarts

**Implemented in source. Windows acceptance and adoption are pending.** See the [design](design.md), [implementation checklist](tasks.md) and [verification plan](verification.md).

## Why

After reboot the application could reach the CPU service but its native primary refused connections. In a separate start attempt Compose timed out after starting containers. Both leave the operator unable to tell whether to repair deployment, restore evidence or retry a file. Increasing worker counts first could make recovery less reliable.

## Goal

1. Recover or explicitly suspend work on a broken route without losing a published generation, completed checkpoints or process ownership evidence.
2. Explain cold-start selection and let an operator safely interrupt indexing for restore.
3. Measure and reduce avoidable serial work on the reported 16-CPU, memory-constrained Windows installation. Treat 3× as a measured target for equivalent work.

## Affected capabilities

| Delta | Incident | Outcome |
|---|---|---|
| [Portable inference](specs/2026-10-25-portable-inference-runtime/spec.md) | 22–24, 28 | Verified routes, safe lifecycle, bounded tuning |
| [Semantic index](specs/2026-10-18-semantic-index-service/spec.md) | 20, 21, 25 | Recoverable jobs and compatible restore |
| [Ingestion](specs/2026-10-04-ingestion-pipeline-driver/spec.md) | 20 | Account for stalls and parser failures |
| [Operator UI](specs/2026-10-11-human-interface-web-ui/spec.md) | 20–28 | Explain limits, errors and actions |

## Compatibility / migration impact

Preserve existing data formats, authentication, strict backend selection, model identity and primary-only queries/media. No driver changes, mandatory host service, WSL reset, automatic source exclusions or full backup per restart. Multiple media endpoints require a separate change to the accepted routing requirement. Deliver fixes in the versioned kit and matched image, including an upgrade test over the reported local modifications.

## Related knowledge

See [context impact](context-impact.md) for accepted requirements, overlapping proposals and ADRs.
