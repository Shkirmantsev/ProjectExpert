# Windows native NVIDIA CUDA and Intel Vulkan recovery

This repair is for the separate Windows work PC. The Linux development PC and
its running installation do not need to change. Source/software validation does
not certify physical Windows GPU operation or speed.

## What failed

The primary offline pack contains Vulkan, including the native path used by
Intel integrated graphics. It intentionally excludes NVIDIA CUDA DLLs. The old
launcher treated that inventory as the full list of available host runtimes and
skipped native CUDA before probing it. Rancher Desktop without NVIDIA container
passthrough therefore reached CPU even when the Windows NVIDIA driver worked.

The launcher now resolves an optional, independently verified native CUDA pack.
The order is container CUDA, native CUDA, native Vulkan, CPU for `auto`. Explicit
`cuda` tries both CUDA transports and then CPU; it does not choose Vulkan.
Explicit `vulkan` uses the native Vulkan runtime; `PI_GPU_DEVICE=Vulkan1`, for
example, selects an Intel iGPU only if the actual probe reports that device.
There is no required Docker engine, driver or CUDA toolkit replacement.

## Obtain the matching kit

Use a newly built/published application image and its matching exported kit.
Restarting an older pinned image cannot install source repairs. Existing
`deployment.env` is preserved on kit upgrade; explicit `PI_IMAGE` overrides still
win. A fresh verified kit writes its immutable application image into the new
environment file; the workspace helper and Windows wrapper also read the verified
release identity when the entry is absent. Source-only/unpublished kits require
an explicit compatible image and cannot invent an OCI digest.

## Offline CUDA import on the Windows PC

The two previously obtained archives can be reused **only** if they match:

| Archive | SHA256 |
|---|---|
| `llama-b11515-bin-win-cuda-12.4-x64.zip` | `9381b20187aef342cf45b8f1a8605e66c244fc0a33176a2406655221522d992e` |
| `cudart-llama-bin-win-cuda-12.4-x64.zip` | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` |

No work-PC download from GitHub/Hugging Face, TLS bypass or global DLL copying
occurs. From the new `.project-intelligence-deploy` directory, inspect local
archives into a **new** private directory outside Git (example paths are chosen
by the operator, not project source paths):

```powershell
.\native-cuda.ps1 -Action inspect -Source 'C:\ApprovedAssets\cuda-archives' -Destination 'C:\ApprovedAssets\cuda-candidate'
```

This uses the existing application image with `--network none`. The output is a
**blocked candidate**, not permission to execute. An independent operator/license
reviewer must inspect the exact archive inventory and actual licenses:

1. Set `licenses/operator-review.json` to `approved: true`,
   `scope: operator-local` and a meaningful `review_id` only after real approval.
2. In `manifest.json`, set the actual per-file `license` expressions, retain
   exact archive-member provenance/revision, update the review file's SHA256,
   and set `release_status: verified`. All files reference the inventoried
   `licenses/operator-review.json` as `license_evidence`.
3. Compute the SHA256 of the final manifest bytes. This independent pin is
   required for every installation/start. Editing any bytes invalidates it.

Do not label NVIDIA DLLs MIT because llama.cpp is MIT. There is no public CUDA
companion approved in this repository; the default asset review is unchanged.

When the reviewed pack and its manifest hash are supplied by your organization,
install and select it in one command. No deployment.env edits are required.

```powershell
.\native-cuda.ps1 -Action install -Source 'C:\ApprovedAssets\cuda-candidate' -ManifestSha256 $nativeManifest
```

The equivalent Make command is `make platform-gpu-install GPU=cuda GPU_PACK=... GPU_PACK_SHA256=...`.
For the bundled Vulkan runtime use `./setup-windows-accelerator.ps1 -Backend vulkan -AssetsOnly`.
An explicit `PI_NATIVE_CUDA_SOURCE` setting overrides the installed selection.

```powershell
$nativeManifest = (Get-FileHash 'C:\ApprovedAssets\cuda-candidate\manifest.json' -Algorithm SHA256).Hash.ToLowerInvariant()
.\native-cuda.ps1 -Action verify -Source 'C:\ApprovedAssets\cuda-candidate' -ManifestSha256 $nativeManifest
$env:PI_NATIVE_CUDA_SOURCE = 'operator-local'
$env:PI_NATIVE_CUDA_LOCAL_ROOT = 'C:\ApprovedAssets\cuda-candidate'
$env:PI_NATIVE_CUDA_MANIFEST_SHA256 = $nativeManifest
$env:PI_ACCELERATOR = 'cuda'
# Set only a device actually reported by the native runtime:
$env:PI_GPU_DEVICE = 'CUDA0'
$env:PI_ACCELERATOR_STRICT = '1'  # optional: fail instead of accepting CPU fallback
.\compose.ps1 up -d
```

These non-secret preferences may be placed in the private installed
`deployment.env` for subsequent starts; do not commit machine paths or credentials.
The installed verified binaries are under
`%LOCALAPPDATA%/ProjectExpert/c/<24-character manifest prefix>/`. The launcher
verifies the entire manifest hash before every activation. The project's
`accelerator/native-cuda/selected.json` still binds the selection to the kit.
A verified existing project-local pack can seed the short cache.
It is isolated from Vulkan and reverified on reuse; old trees/caches are retained.
The candidate binds to the **exact primary asset manifest**. A different primary
release requires a newly reviewed matching manifest, rather than bypassing checks.

A future independently approved OCI companion uses
`PI_NATIVE_CUDA_SOURCE=reviewed-oci`, immutable `PI_NATIVE_CUDA_IMAGE` and
`PI_NATIVE_CUDA_MANIFEST_SHA256`. Pre-pull the approved image using ordinary
verified registry transport; the resolver uses `create --pull never` and never
adds a companion download to normal CPU/Vulkan startup.

## Serving, selection and performance

A successful device list alone is insufficient. The native server must load the
pinned model/projector and expected alias. Before activating production, a real
authenticated container-to-host request must return a finite 768-dimensional
embedding. Failure remains an explicit diagnostic, never GPU success.

Native serving uses the address verified from inside the application network
and the configured port (8769 by default). The managed host runtime binds beyond
loopback so Docker/WSL can reach it and requires the private API key file. Retain
Windows Firewall restrictions for the required Docker/WSL network; the launcher
does not change firewall rules. DLL resolution uses the isolated verified runtime
directory and Windows system directories, without relying on a host CUDA toolkit.

The Q8 projector stays on CPU; the shared policy retains GPU fit/memory limits.
In Auto, an NVIDIA MX550 can provide CUDA while Intel Iris Xe provides a
separate native Vulkan text worker. The CPU route can also process text batches
when the measured combination wins. The additional Vulkan worker uses its own
kit-owned process, key and diagnostics under `accelerator/pool-vulkan`.
It prefers port 8771 and skips ports assigned to other kit services.
`PI_EMBED_POOL_VULKAN_PORT` can select an unused private host port.
Allow the Docker/WSL network to reach that port when using the worker. The kit
verifies inference from the application container before including it.
Explicit CUDA/Vulkan is not rejected just because CPU benchmarks faster. `auto`
retains the existing same-corpus speed comparison and may legitimately choose
CPU. Select an explicit backend to distinguish availability from that optimization.

Explicit CPU skips native probes and copying the multi-GB offline pack onto the
host. Optional CUDA verification streams archive/member hashes with bounded
memory; installed assets are reused without repeated extraction. Source-parser
parallelism, batching, private caches and embedding identities are unchanged.
A transport change alone does not force reindexing. No speedup on MX550/Intel is
claimed until measured on that PC.

## Diagnostics and work-PC acceptance

Read private `accelerator/plan.json`, `probes.json`, `container-probe.json`,
`devices-cuda.txt`, `devices-vulkan.txt` and runtime logs. New plans retain the old
fields and add requested/selected backend, transport, rejection details, asset
identities and successful embedding smoke. Do not publish raw private logs.

Missing pack, bad pin/approval, missing selected device, probe timeout/nonzero
exit, server/model failure and failed serving-path smoke are distinct. Container
errors distinguish unavailable GPU, interrupted asset transfer and disconnected
Docker engine. No automatic destructive retry or cache cleanup is used.

Run the packaged path under **Windows PowerShell 5.1 and PowerShell 7**:

1. Check `nvidia-smi` and the actual Rancher Docker engine without changing them.
2. Start explicit CUDA with the reviewed pack. Check the real CUDA0/MX550 probe,
   the verified executable's PID/path, `plan.backend=cuda`,
   `transport=native-windows` and `embeddingSmoke.ok=true`.
3. Index a sanitized small project, retrieve through MCP, warm restart and run
   incremental indexing. Record startup, embedding latency/throughput, memory and
   cache hits. Do not upload confidential corporate source to CI.
4. Stop via `stop.ps1`; repeat explicit Vulkan with the actual Intel device, then
   CPU. Existing local knowledge must remain available. CPU without CUDA source
   must not copy/probe optional native runtimes.
5. Repeat offline after approved pulls are cached. No model/runtime web downloads
   should occur. Strict missing-GPU mode must fail before production/index startup.

These hardware checks are **NOT RUN** on the Linux development machine. The
shared Windows CI acceptance is software/fixture evidence, not MX550 certification.

## Rollback

Stop only the kit-owned native process with `stop.ps1`. Restore the prior backed-up
kit/image and operator environment, or select `PI_ACCELERATOR=cpu` / verified
`vulkan` and disable the optional CUDA source. Retain all model, workspace,
SQLite/index volumes, cache directories and Git knowledge. Never use `down -v`,
volume prune, a TLS bypass or driver replacement as recovery steps.

## Recovering an interrupted activation

Windows start and stop serialize launcher operations for the same kit.
A managed stop can interrupt a Compose readiness wait and waits up to 60
seconds for the launcher lock. If Docker state is unknown, the launcher
preserves workers and `accelerator/activation-pending.json`.
Once Docker responds, retry managed start to revalidate the plan. Managed stop
can remove the containers before attempting native cleanup. When native
process ownership is ambiguous, inspect the reported identity failure and
keep the ownership records for cleanup. Never stop a process based on its
port or PID alone.

`PI_EMBED_POOL_THREADS` overrides the per-worker thread request. On Auto
with a CUDA candidate, the launcher caps optional CPU and Vulkan document
workers against a shared host-derived ceiling before either starts. The
parser and primary native runtime have independent limits.

For the opt-in two-slot experiment, set `PI_NATIVE_PARALLEL=2` in
deployment.env and perform a managed stop and start. Each slot retains
4096 tokens with the shipped profile. Client media requests remain
singleton requests and use the native primary. Check peak VRAM, shared
memory and query p95 before retaining two slots. Revert with a managed stop,
remove the setting, and start again.

A failed non-strict first container CUDA start retries on CPU once.
If first activation still fails, the launcher can stop its one newly
observed production service after rechecking the running ID. A failed
replacement can restore the old primary and its reachable pool. A rollback
still reports the requested start as failed. Check the saved plan before
retrying. A cleanup warning means managed stop should be retried.

## Investigating low GPU activity

1. Check the actual backend, transport and documentPool in
   `accelerator/plan.json`. A reachable route must also pass the indexing
   benchmark before it receives pooled text. Keep Auto and batching enabled
   for this comparison. Explicit device selection can bypass the pool.
2. On the active runtime volume, compare `document-pool.json` with the
   current indexing job ID. Record state, devices, reason and
   `completed_text_inputs` at two points during embedding. Counts include
   repeated text inputs and exclude queries, media and calibration.
   Small updates and cache hits may never qualify the pool. Cold calibration
   needs 1,024 uncached text inputs and a window of at least 65.
3. Compare CUDA compute and Intel compute activity during the same interval
   with new vectors per second, parser throughput, query p95 and memory.
   A flat counter for an eligible worker warrants checking its route and
   benchmark result. A media-heavy window keeps images on the primary.
   Do not infer a throughput improvement from GPU percentages alone.

## Docker Desktop with Hyper-V and Postman

Select the Hyper-V Linux-container backend in an all-users installation of
Docker Desktop. The kit still runs Linux containers. In PowerShell, check
`docker context show`, `docker info --format '{{.OSType}}'` (expect `linux`),
and `docker compose version` before starting the deployment. Workspace volumes
belong to the selected Docker engine. Import the workspace and restore a verified
checkpoint or portable snapshot in the new engine if switching from WSL 2.
[Docker Desktop Windows installation](https://docs.docker.com/desktop/setup/install/windows-install/).

For Hyper-V, the accelerator runs as a verified native Windows llama-server
or the kit uses its CPU sidecar. Docker Desktop's `--gpus` passthrough to
Linux containers uses the WSL 2 backend.
[Docker Desktop GPU support](https://docs.docker.com/desktop/features/gpu/).


Run `make platform-start` and use the published loopback URL reported by the
launcher. The production container verifies its Windows host route before
using a native embedding server. During detached Compose startup the kit
retries short backend connection failures twice. If the Docker daemon remains
unavailable, restart the engine and rerun `make platform-start` so the pending
activation can be reconciled.

Import the [ProjectExpert Postman collection](ProjectExpert.postman_collection.json).
Use the Windows desktop app or the Postman web app with the Desktop Agent.
Set `base_url` to the launcher's loopback URL and, if configured, put
`pi_ui_token` in a private local Postman environment for administrator
requests. Try **Liveness**, **Search readiness**, and **Retrieve evidence** in
that order. Use the same collection to exercise the pause and resume API.
[Postman Desktop Agent](https://learning.postman.com/docs/getting-started/basics/about-postman-agent/).

For the 2 GiB MX550, begin with the default single native slot. The Q8 projector
runs on the CPU, and Windows reports shared GPU memory separately from
dedicated VRAM. A shared-memory number alone cannot identify paging or a leak.
For a comparable measurement, record peak and idle dedicated VRAM, shared GPU
memory, and the llama-server process's private working set during the same
media workload. Compare the default profile with `PI_ACCELERATOR=cpu` and keep
two slots only if the physical test shows a throughput benefit within memory
limits. Windows Auto requires a 15% CPU-to-GPU latency lead before selecting GPU
as the primary when running its cold-start comparison.
