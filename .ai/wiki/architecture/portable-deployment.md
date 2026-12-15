---
id: architecture.portable-deployment
title: Portable production deployment and model lifecycle
kind: architecture
status: active
summary: Observed CPU and optional GGUF runtime boundaries, setup, persistence, release flow and verification limits.
sourceRefs:
  - Containerfile
  - distribution/deployment/
  - pi_platform/cli/main.py
  - pi_platform/core/orchestration/repository_indexing.py
  - .github/workflows/publish-oci-container.yml
related:
  - adr.0029-portable-model-runtime-and-oci-kit
  - interfaces.one-command-ux
  - modules.retrieval
maintenance:
  mode: authored
---

# Portable production deployment

The production image is Linux amd64. Windows runs the application through Docker
Desktop or Rancher Desktop with WSL2/Linux containers. The exported kit defaults to EmbeddingGemma 2
Q8_0 plus its pinned multimodal projector, served by llama.cpp. The standalone
application image defaults to `gemma-torch`, because it has no managed sidecar.
The diagnostic core image uses hashing rather than semantic inference.

## Runtime selection and ownership

Linux runs CPU, Vulkan or CUDA inference in a sidecar. Windows can use container
CUDA or a native CUDA or Vulkan service reachable from Docker. Its CPU inference
stays in the container.
Auto selection probes actual runtime devices and compares successful embeddings
against CPU. Software rasterizers and failed candidates are rejected. Missing
measurements select CPU. Native Windows startup preserves engine DNS and probes
the actual production network before selecting the host endpoint. Explicit GPU selection still requires usable inference,
but does not require outperforming CPU. CPU threads and GPU free-memory fit margins
come from the inference plan; PDF/OCR processing remains on CPU.

The kit wires the primary backend into production retrieval and media.
Managed **Hybrid** uses that GPU with its multimodal projector on CPU. With
Auto, the kit can provision distinct CPU, CUDA and integrated Vulkan endpoints.
The indexer compares document throughput and compatibility before it distributes
text cache misses. **Multi-device** identifies workers that completed batches.
The profile identity and index publication path remain shared across backends.

Model and projector downloads are hash-checked and cached separately from target
repository indexes. PDF assets are prepared only when needed. The target owns
canonical knowledge and `.project-intelligence-cache/`. Distinct runtime profiles
isolate vector namespaces. Text and repository/PDF images are supported;
audio/video repository ingestion is not exposed.

## Startup and security

Launchers report the service URL and provide a separate full index readiness check.
GPU setup failures fall back to CPU under the default policy. Windows strict
accelerator startup requires the requested GPU. The version monitor accepts the identity published by bootstrap
so startup-generated configuration does not immediately invalidate readiness;
subsequent user edits still trigger refresh.

The UI binds to loopback. The managed native GGUF runtime uses a bearer key and
checks model identity. Operators can select a custom port or disable embedding
API authentication for the private managed sidecar.
The upgraded managed kit mounts a stdlib child supervisor read-only and exposes
its authenticated controller only inside the Compose network. UI selections
use a stdlib-only Python bundle prepared from the application image in the model
volume, avoiding a system-Python assumption in CUDA/Vulkan runtime images. Choices
persist as explicit ignored operator overrides, apply before indexing and follow
an observable job. On Linux, available `/dev/dri` access is also exposed when
starting on CPU, enabling later UI Vulkan selection. Image changes, CUDA device
provisioning and native Windows service control remain host deployment actions.
Current mode is read from the child controller; a cached deployment profile is
not treated as live device evidence. No Docker socket is mounted.

Optional `PI_UI_TOKEN` protects the product API, separate from the internal
embedding key and optional chat credentials. The default local installation
does not configure this operator-defined password. Public authentication
metadata reveals only whether a token is required, and the UI explains the
empty field when unconfigured. The exported Compose forwards an operator's
private `PI_UI_TOKEN`; matching bearer credentials must be configured in clients.
Windows firewall access should be limited to Docker/WSL. Credentials are runtime
inputs, never shipped in the image. Existing exported kit files are preserved;
upgrade explicitly using a separately exported kit and its tested image digest.

On POSIX, a root-run exporter inherits the project parent's UID/GID for a new or
root-owned kit. Re-export repairs root-owned managed files (including preserved
operator environment files) and generated backups; it retains an explicit existing
non-root kit owner. Repair is bounded to exporter-owned entries, skips link targets
and unrelated files, and does not recursively change target-project ownership.

Application images enable project-owner CLI execution. On POSIX startup as root,
the CLI repairs the private project cache and known HF/XDG model-cache paths,
preserves access to the internal model key, sets a private cache HOME, clears
supplementary groups and drops GID/UID to the non-root project owner before
dispatching writers. Subsequent indexing, UI jobs and CLI writes inherit that
identity. This prevents new root-owned cache entries rather than repeatedly
repairing them after writes. Runtime-store and CLI hydration, materialisation and
ingestion locks live under the selected cache's `locks/` directory, so a read-only
application working directory needs no writable `tmp/` directory.
Host/non-root execution is unchanged; source-tree
ownership and external link targets are not recursively modified.

Compose application entrypoints explicitly prepare project-user execution before
CLI dispatch. Images without that preparation module fail before writing target
files, including image overrides and invocation without `deployment.env`. The
matching default image remains embedded in published kits, so quick start needs
no manual image or UID configuration. Old exported templates must be upgraded to
gain this guard; restarting an old pinned image cannot install source fixes.

Wiki atomic writes keep temporary content private, then apply the existing
destination's ordinary access bits before replacement. New pages default to
`0644` on POSIX; existing restrictive modes remain restrictive. This prevents
navigation/page updates from silently resetting a reviewed access policy to
`NamedTemporaryFile`'s `0600`. It does not broaden private runtime credentials.

## Help-first commands and the effective address — 2026-10-27

- The exported kit's Makefile is **help-first**: bare `make` and
  `make help` print the command list and change nothing. They need
  neither Docker, nor Python, nor `deployment.env`. Startup is
  explicit: `make platform-start` (or `start.sh` / `start.ps1`).
- The reported address is the *effective* one. The control port is
  resolved the way Compose resolves it: the shell environment
  overrides `deployment.env`, `deployment.env` is read as plain
  text (never executed), and `8765` is the fallback. A failed
  readiness never prints `Ready:` and always returns a nonzero exit
  code.
- Every launcher invocation uses the **complete applicable Compose
  topology**: the production service, the one-shot `model-setup`
  and the `embeddings` sidecar are declared together, also for the
  inference-plan and benchmark helpers. A reduced configuration
  made Compose report the healthy sidecars as orphans. The plan
  before the backend is known uses the provisional CPU overlay and
  still starts only the production service (`--no-deps`).
- Nothing is deleted automatically. The launchers never pass
  `--remove-orphans`; a genuinely unrelated container in the same
  project stays visible and stays running.

## Related

- [`adr.0029-portable-model-runtime-and-oci-kit`](../adr/0029-portable-model-runtime-and-oci-kit.md)
- `distribution/deployment/README.md`

## Delivery and evidence

PR/source jobs materialize the approved independently pinned asset inventory and
use its actual local Docker image ID for denied-egress validation before registry
publication. Workspace/helper and PR export checks use `deployment-kit-candidate`,
which retains source publication metadata. Normal `deployment-kit` builds and
non-PR production promotion still require the immutable published asset identity.

The publication workflow builds and tests PRs without publishing. Pushes to dev,
development and main publish the tested image and a digest-bound deployment kit.
Publication completes after the production gates; the independent core job can
finish earlier. Branch-tagged kit fetches use `docker run --pull=always` to avoid
local stale tags. Export preserves existing files, so upgrading an installed kit
requires adopting its new digest and checking any `PI_IMAGE` override.
Local tests do not prove that a remote branch alias exists. Physical Windows/CUDA
acceptance and remote publication must be recorded separately from software tests.
The broader portable-OCI change remains active until its acceptance is complete.

See [installation](../../../docs/PRODUCTION_INSTALL.md),
[kit operation](../../../distribution/deployment/README.md), and
[review evidence](../../../docs/RUNTIME_PYTHON_REVIEW.md).

## Managed fast workspace — observed implementation, 2026-11-10

The current Windows `workspace.ps1` selects managed storage for `auto` and `volume`.
Linux `workspace.sh` uses volumes for WSL `/mnt/<drive>` paths in `auto`, otherwise
bind; explicit `bind` and `volume` select their named modes. The earlier description of `auto` as bind
was stale relative to the implementation. A host-native checksummed Go helper pins a local Docker
context, prepares compatible image/volume/canonical-host access, and reconciles
verified source manifests before mutating startup commands. The last Compose
overlay changes production mounts only: read-only source at `/repo`, direct writable
host canonical knowledge, and writable nested runtime cache. Existing inference
profiles, models, services and endpoints retain their existing configuration.

The importer and full indexing/publication pass share the source-generation lease;
unfinished import fails closed. Native filesystem events supplement complete scans
and periodic hash verification. Repository `.projectexpert-workspaceignore`,
`PI_WORKSPACE_EXCLUDE` and the 1 GiB default per-file limit bound transfer; exclusions
remove mirror entries after complete reconciliation and never remove host files.

Runtime checkpoints use coordinated SQLite online backup plus compatible derived
files and a checksummed manifest. Host completion follows verification/final rename.
Snapshots exclude credentials/private settings/models, are bounded to 20 GiB each,
and retain at most three good snapshots toward a 40 GiB budget while keeping the
newest good snapshot. Automatic backup follows observed index generations and a
30-minute interval, with a one-minute minimum. Explicit restore requires stopped
writers, imports into an inactive volume and preserves the previous runtime.

OS advisory supervisor/operation locks release on process death. Session supervision
is the default; user login hooks require an explicit registration command. Software
tests/rendered Compose evidence do not prove native Windows/PowerShell/GPU behavior,
reboot or power-loss durability. Measured platform acceptance remains pending;
proposed OpenSpec requirements remain distinct from current accepted specs.

See [operator guide](../../../docs/FAST_WORKSPACE.md),
[ADR 0032](../adr/0032-managed-fast-workspace.md), and
[active design](../../../openspec/changes/add-managed-fast-workspace/design.md).

## Windows native GPU recovery — observed software, 2026-11-16

The Windows launcher resolves optional native CUDA independently of the standard
Vulkan inventory, including offline operator-local candidates and a future approved
immutable OCI companion. Both use exact archive, per-file, provenance, approval and
primary-manifest checks. The primary assets/default downloads remain unchanged.
Intel Vulkan/iGPU probing does not depend on loader/PATH hints. Explicit CPU skips
native host copy/probes. Native activation validates an authenticated finite
768-dimensional embedding from the application container through the host endpoint.

PS5.1/7 share a .NET process probe helper and the publication workflow requires the
same launcher acceptance used by asset verification. Fresh kit image resolution
uses the matching immutable release identity while preserving overrides/upgrades.
Physical Windows5.1, MX550/Intel inference and measured throughput remain external
acceptance, not demonstrated by Linux PowerShell7 fixtures. No live Linux install
was changed. See [recovery guide](../../../distribution/deployment/WINDOWS_NATIVE_GPU_RECOVERY.md) and
[ADR0037](../adr/0037-isolated-offline-windows-cuda-runtime.md).


The PR28 follow-up checks original ZIP member metadata before host-specific
normalization, so separators and NUL bytes cannot disappear before strict native
asset path validation. Host-independent fixtures retain actual malformed ZIP names
and exact operator dotenv bytes. This preserves the earlier archive/upgrade
contracts; see the recovery change's verification evidence.

## Production recovery follow-up — observed software, 2026-11-18

Generated `.claude/worktrees` paths are pruned in both discovery boundaries.
Workspace stop signals before waiting, cancels scans at safe boundaries and
reports `STOP_PENDING` rather than terminating an active atomic importer. Normal
shutdown no longer starts a blocking backup first; Windows `stop.ps1 -Backup` is
explicit backup-and-stop and aborts on backup error. The stop deadline defaults
to 15 seconds. Private operation status contains phase/count/timing, not source text.

Native asset extraction uses staging and verifies before renaming into the active
cache path. `-RepairAssets` explicitly stages a replacement and preserves the old
pack after success. Sanitized `accelerator/asset-verification.json` records release
pins, requested backend, verifier code and exit status. Actual work-PC pack failure
remains unclassified until that diagnostic is collected; no checksum/license rule
is weakened. Native host serving binds 0.0.0.0 for authenticated Docker/WSL access,
with Windows Firewall restricting reachability to the intended host/container peers.
See [recovery guide](../../../docs/PRODUCTION_SOURCE_RECOVERY.md).

## Migration stabilization boundaries

The application worker owns staged Git verification and root publication. The
browser submission queues the exact reviewed IDs. The managed workspace
supervisor separately schedules verified host checkpoints using its persisted
last successful backup. A scheduled checkpoint is a private full recovery
artifact, while a Git snapshot contains filtered portable records.
Zero-byte image inputs are attributed to the source stage before inference.

## Candidate activation and search continuity

The Windows launcher probes into a candidate plan and atomically records it
after Compose accepts the selection. Native stop matches the saved PID,
executable and creation file-time, including runtimes in per-user Vulkan and
CUDA asset caches. The managed workspace distinguishes interruptible transfer
from fenced commit.

HTTP retrieval and MCP semantic search pin one published runtime. While an
update runs, the same checkout may still use the previous runtime with a
stale marker. A changed retrieval policy or an exact-version request while
refreshing requires a compatible publication. Stage status includes pending
work and publishing. See the [readiness contract](../interfaces/runtime-readiness.md).

## Windows activation recovery in source

The launcher takes an exclusive kit lock during managed start and stop. A
failed Compose activation preserves native ownership records and records
pending reconciliation. A subsequent managed start checks the production
container's model identity on all advertised routes. A failed replacement
can restore the prior verified pool before retiring candidate-only workers.
A managed stop can signal an in-progress Compose readiness wait.
Windows failure injection and upgrade acceptance remain pending. See the
[activation decision](../../../openspec/changes/fix-windows-index-recovery/architecture-decision.md).
