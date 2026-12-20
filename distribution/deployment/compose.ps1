# General Compose wrapper for product Make targets on Windows.
#
# The backend is detected automatically: setup-windows-accelerator.ps1 probes
# the pinned native runtime for CUDA and Vulkan, and the shared Python policy
# selects the validated device. When no GPU candidate validates the managed
# CPU sidecar container is used instead. An unavailable GPU is a downgrade,
# never a startup failure.
#
# A GPU that works but is SLOWER than the CPU baseline is also not selected:
# the native service and the CPU sidecar are measured with the same corpus
# and the GPU is only kept when it is measurably faster. A measurement that
# cannot be obtained falls back to the CPU profile.
$ErrorActionPreference = 'Stop'
# Restore all process environment changes, including workspace configuration.
$savedEnvironment = @{}
foreach ($item in Get-ChildItem Env:) { $savedEnvironment[$item.Name] = $item.Value }
$composeArgs = $args
. (Join-Path $PSScriptRoot 'workspace.ps1')
. (Join-Path $PSScriptRoot 'container-cuda.ps1')
. (Join-Path $PSScriptRoot 'native-process.ps1')


function Measure-Endpoint([string]$Endpoint, [string[]]$Files) {
    # Measure the embedding latency of a running runtime. Returns the median
    # in milliseconds, or $null when the runtime cannot be measured. The
    # caller supplies the complete applicable Compose topology: a reduced file
    # set would make the running sidecars look like orphans to Compose.
    $raw = Invoke-WorkspaceCompose --env-file deployment.env @Files `
        run --rm --no-deps -T production `
        inference benchmark --endpoint $Endpoint --iterations 20 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $raw) { return $null }
    $text = ($raw -join "`n")
    $match = [regex]::Match($text, '"median_ms"\s*:\s*([0-9.]+)')
    if (-not $match.Success) { return $null }
    return [double]$match.Groups[1].Value
}

function Measure-CpuSidecar {
    # Start the managed CPU sidecar, measure it and stop it again.
    $files = @('-f','compose.yaml','-f','compose.accelerator.yaml','-f','compose.cpu.yaml')
    Invoke-WorkspaceCompose --env-file deployment.env @files up -d --wait --wait-timeout 1800 embeddings *> $null
    if ($LASTEXITCODE -ne 0) { return $null }
    try {
        return Measure-Endpoint "http://embeddings:$($env:PI_LLAMA_PORT)" $files
    } finally {
        Invoke-WorkspaceCompose --env-file deployment.env @files stop embeddings *> $null
    }
}

function Resolve-PlanWithMeasurements($Plan, $Measurements) {
    # Ask the shared Python policy again, now with the measured latencies.
    $probeOutput = Get-Content -LiteralPath (Join-Path $PSScriptRoot "accelerator/devices-$($Plan.backend).txt") -Raw
    $errorPath = Join-Path $PSScriptRoot "accelerator/devices-$($Plan.backend)-error.txt"
    if (Test-Path -LiteralPath $errorPath) { $probeOutput += Get-Content -LiteralPath $errorPath -Raw }
    $evidence = @{
        platform = 'windows'
        candidates = @(
            @{ backend = $Plan.backend; ok = $true; exit_code = 0; output = $probeOutput }
            @{ backend = 'cpu'; ok = $true; exit_code = 0; output = '' }
        )
        measurements = $Measurements
    }
    $json = $evidence | ConvertTo-Json -Depth 6 -Compress
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    # The decision is asked before the backend is known, so the provisional CPU
    # overlay supplies the complete service topology. The plan only runs the
    # production service (--no-deps).
    $raw = Invoke-WorkspaceCompose --env-file deployment.env -f compose.yaml `
        -f compose.accelerator.yaml -f compose.cpu.yaml `
        run --rm --no-deps -T production inference plan --evidence-b64 $encoded 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $raw) { return $null }
    try {
        return (($raw -join "`n") | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Use-AcceleratorPlan($Plan) {
    $env:PI_ACCELERATOR = $Plan.backend
    $env:PI_GPU_DEVICE = $Plan.device
    $env:PI_FIT_TARGET = "$($Plan.fit_target_mib)"
    $env:PI_EMBEDDING_DEVICE = $Plan.backend
    if ($Plan.transport -eq 'external-windows') {
        return Get-ExternalLlamaFiles $Plan
    }
    if ($Plan.backend -eq 'cpu') {
        return @('-f','compose.accelerator.yaml','-f','compose.cpu.yaml')
    }
    if ($Plan.transport -eq 'container') {
        return @('-f','compose.accelerator.yaml','-f','compose.cuda.yaml')
    }
    $env:PI_NATIVE_LLAMA_ENDPOINT = $Plan.endpoint
    $env:PI_NATIVE_MEDIA_SLOTS = if ($Plan.nativeSlots -eq 2) { '2' } else { '1' }
    return @('-f','compose.windows-gpu.yaml')
}

function Get-ExternalLlamaFiles($Plan) {
    $env:PI_NATIVE_MEDIA_SLOTS = '1'
    $env:PI_NATIVE_LLAMA_ENDPOINT = $Plan.endpoint
    $env:PI_ACCELERATOR = 'auto'
    $env:PI_GPU_DEVICE = ''
    $env:PI_NATIVE_LLAMA_AUTH = $(if ($Plan.auth -eq 'none') { 'none' } else { 'managed-token' })
    $env:PI_NATIVE_LLAMA_PRIVATE = $(if ($Plan.auth -eq 'none') { '1' } else { '0' })
    @('-f','compose.windows-gpu.yaml')
    if ($Plan.auth -eq 'token-file') {
        $env:PI_NATIVE_LLAMA_TOKEN_FILE = $Plan.tokenFile
        @('-f','compose.windows-llama-token.yaml')
    }
}

function Use-DocumentPool($Pool) {
    $env:PI_EMBED_POOL_PLAN = $Pool.identity
    $env:PI_EMBED_POOL_CPU = $Pool.cpu
    $env:PI_EMBED_POOL_CUDA = $Pool.cuda
    $env:PI_EMBED_POOL_VULKAN = $Pool.vulkan
    $env:PI_EMBED_POOL_VULKAN_MAIN_KEY = $(if ($Pool.nativeVulkanEndpoint) { '1' } else { '0' })
    $env:PI_EMBED_POOL_CUDA_DEVICE = $Pool.cudaDevice
    $env:PI_EMBED_POOL_THREADS = Get-DocumentPoolThreads
    @('-f','compose.embedding-pool.yaml')
    if ($Pool.native) { @('-f','compose.embedding-pool-native.yaml') }
}

function Remove-InactiveDocumentWorkers($Pool) {
    $cleanupFailed = $false
    if (-not $Pool -or -not $Pool.vulkan -or $Pool.vulkan -eq 'primary' -or $Pool.nativeVulkanEndpoint) {
        try { Stop-OwnedNativeRuntime $poolCache }
        catch { $cleanupFailed = $true; Write-Warning 'The inactive native document worker could not be retired.' }
    }
    if (Test-Path -LiteralPath $poolMarker) {
        $services = @('embedding-cpu','embedding-cuda')
        $unneeded = @($services | Where-Object { -not $Pool -or $_ -notin $Pool.workers })
        if ($unneeded.Count -gt 0) {
            try {
                $cleanup = @('-f','compose.yaml','-f','compose.embedding-pool.yaml')
                Invoke-WorkspaceCompose --env-file deployment.env @cleanup stop @unneeded | Out-Host
                if ($LASTEXITCODE -ne 0) { throw 'Optional worker stop failed' }
            } catch {
                $cleanupFailed = $true
                Write-Warning 'An inactive optional container could not be retired. Retry with platform-stop if needed.'
            }
        }
        if (-not $Pool -and -not $cleanupFailed) { Remove-Item -LiteralPath $poolMarker }
    }
}

function Start-DocumentWorkers($Pool, [string[]]$Files) {
    $ready = @()
    foreach ($worker in $Pool.workers) {
        try {
            Invoke-WorkspaceCompose --env-file deployment.env @Files up -d --wait --wait-timeout 60 --pull never $worker | Out-Host
            if ($LASTEXITCODE -ne 0) { throw 'Optional worker startup failed' }
            $ready += $worker
        } catch {
            Write-Warning "Optional worker $worker could not be verified and is excluded from the plan."
            if ($worker -eq 'embedding-cpu') { $Pool.cpu = '' }
            if ($worker -eq 'embedding-cuda') { $Pool.cuda = ''; $Pool.cudaDevice = '' }
        }
    }
    $Pool.workers = $ready
}

function New-DocumentPool($Plan, $GpuCandidate, [string]$Cache) {
    $pool = @{
        cpu=''; cuda=''; vulkan=''; cudaDevice=''; identity=''; native=$false
        nativeCudaEndpoint=''; nativeVulkanEndpoint=''; vulkanDevice=''; workers=@()
    }
    if ($Plan.backend -eq 'cpu') {
        $pool.cpu = 'primary'
    } else {
        $pool.cpu = "http://embedding-cpu:$($env:PI_LLAMA_PORT)"
        $pool.workers += 'embedding-cpu'
    }
    if ($Plan.backend -eq 'cuda') {
        $pool.cuda = 'primary'
        $pool.cudaDevice = $Plan.device
    } elseif ($GpuCandidate -and $GpuCandidate.backend -eq 'cuda') {
        $pool.cudaDevice = $GpuCandidate.device
        if ($GpuCandidate.transport -eq 'container') {
            $pool.cuda = "http://embedding-cuda:$($env:PI_LLAMA_PORT)"
            $pool.workers += 'embedding-cuda'
        } elseif ($GpuCandidate.endpoint -and (Get-OwnedNativeRuntime $Cache)) {
            $pool.cuda = $GpuCandidate.endpoint
            $pool.nativeCudaEndpoint = $GpuCandidate.endpoint
            $pool.native = $true
        }
    }
    $vulkanDevice = ''
    if ($Plan.backend -eq 'vulkan') {
        $pool.vulkan = 'primary'
        $vulkanDevice = $Plan.device
    } elseif ($GpuCandidate -and $GpuCandidate.backend -eq 'vulkan' -and
        $GpuCandidate.endpoint -and (Get-OwnedNativeRuntime $Cache)) {
        $pool.vulkan = $GpuCandidate.endpoint
        $pool.nativeVulkanEndpoint = $GpuCandidate.endpoint
        $pool.native = $true
        $vulkanDevice = $GpuCandidate.device
    } elseif ($pool.cuda) {
        $reservedPorts = @($env:PI_LLAMA_PORT, '8770', (Get-WorkspaceValue 'PI_CONTROL_PORT'),
            (Get-WorkspaceValue 'PI_OPEN_WEBUI_PORT'))
        $poolPort = Get-WorkspaceValue 'PI_EMBED_POOL_VULKAN_PORT'
        if (-not $poolPort) {
            $poolPort = @('8771','8772','8773','8774') |
                Where-Object { $_ -notin $reservedPorts } | Select-Object -First 1
        }
        try {
            if ($poolPort -notmatch '^[1-9][0-9]{0,4}$' -or [int]$poolPort -gt 65535 -or
                $poolPort -in $reservedPorts) {
                throw 'The worker port must differ from the other deployment ports.'
            }
            $workerPlan = Join-Path $Cache 'pool-vulkan/plan.json'
            $workerArgs = @{Backend='vulkan'; PoolWorker=$true; Port=[int]$poolPort; PlanPath=$workerPlan}
            & (Join-Path $PSScriptRoot 'setup-windows-accelerator.ps1') @workerArgs | Out-Host
            $worker = Get-Content -LiteralPath $workerPlan -Raw | ConvertFrom-Json
            if ($worker.backend -eq 'vulkan' -and $worker.embeddingSmoke.ok) {
                $pool.vulkan = $worker.endpoint
                $vulkanDevice = $worker.device
                $pool.native = $true
            }
        } catch {
            Write-Warning 'The independent Vulkan document worker is unavailable. The primary runtime remains usable.'
        }
    }
    $routes = @($pool.cpu,$pool.cuda,$pool.vulkan)
    if (@($routes | Where-Object { $_ }).Count -lt 2) { return $null }
    $pool.vulkanDevice = $vulkanDevice
    $pool.identity = "windows:$($Plan.backend):$($pool.cudaDevice):$($vulkanDevice):$($pool.vulkan)"
    return [pscustomobject]$pool
}

function Test-ActiveProductionRoutes($Plan, $Pool, [string[]]$Files, [string]$Worker) {
    # Use the same key selection, transport restrictions and pinned model as
    # ingestion. A one-off production service probes optional workers before
    # activation. The live consumer verifies all routes again after startup.
    $expected = @{
        backend=$Plan.backend; transport=$Plan.transport
        endpoint=$(if ($Plan.transport -eq 'container') { "http://embeddings:$($env:PI_LLAMA_PORT)" } else { $Plan.endpoint })
        slots=$(if ($Plan.nativeSlots -eq 2) { '2' } else { '1' })
        cpu=''; cuda=''; vulkan=''; worker=$Worker
    }
    if ($Pool) {
        foreach ($name in @('cpu','cuda','vulkan')) { $expected[$name] = [string]$Pool.$name }
    }
    $probe = @'
import base64, json, os, sys
from pi_platform.adapters.retrieval.managed_document_pool import _worker
from pi_platform.adapters.retrieval.llama_cpp_embedding_model import LlamaCppEmbeddingModel
expected = json.loads(base64.b64decode(sys.argv[1]))
# Match the production UID without running cache repair during a health probe.
if os.geteuid() == 0:
    owner = os.stat(os.environ["PI_TARGET_ROOT"])
    if owner.st_uid:
        os.setgroups([])
        os.setgid(owner.st_gid)
        os.setuid(owner.st_uid)
primary = LlamaCppEmbeddingModel(timeout=5)
if primary.endpoint != expected["endpoint"] or os.environ.get("PI_INFERENCE_BACKEND") != expected["backend"]:
    sys.exit(1)
if expected["transport"] == "native-windows":
    if os.environ.get("PI_NATIVE_MEDIA_SLOTS", "1") != expected["slots"]:
        sys.exit(1)
if not expected["worker"] and "text" not in primary.capabilities(refresh=True)["input_modalities"]:
    sys.exit(1)
for name in ("cpu", "cuda", "vulkan"):
    if expected["worker"] and name != expected["worker"]:
        continue
    route = os.environ.get("PI_EMBED_POOL_" + name.upper(), "")
    if route != expected[name]:
        sys.exit(1)
    if route and route != "primary":
        worker = _worker(name, route, primary)
        if "text" not in worker.capabilities(refresh=True)["input_modalities"]:
            sys.exit(1)
'@
    try {
        $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($probe))
        $config = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($expected | ConvertTo-Json -Compress)))
        $command = "import base64;exec(base64.b64decode('$encoded'))"
        if ($Worker) {
            Invoke-WorkspaceCompose --env-file deployment.env @Files run --rm --no-deps -T --entrypoint python production -c $command $config *> $null
        } else {
            Invoke-WorkspaceCompose --env-file deployment.env -f compose.yaml exec -T production python -c $command $config *> $null
        }
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Clear-DocumentRoutes {
    foreach ($name in @('PLAN','CPU','CUDA','VULKAN','VULKAN_MAIN_KEY','CUDA_DEVICE')) {
        [Environment]::SetEnvironmentVariable("PI_EMBED_POOL_$name", $null, 'Process')
    }
}

function Confirm-DocumentWorkers($Plan, $Pool, [string[]]$Files) {
    Start-DocumentWorkers $Pool $Files
    foreach ($name in @('cpu','cuda','vulkan')) {
        if (-not $Pool.$name -or $Pool.$name -eq 'primary') { continue }
        if (-not (Test-ActiveProductionRoutes $Plan $Pool $Files $name)) {
            Write-Warning "Excluding unreachable document route $name from the active plan."
            $Pool.$name = ''
            $Pool.workers = @($Pool.workers | Where-Object { $_ -ne "embedding-$name" })
            if ($name -eq 'cuda') { $Pool.nativeCudaEndpoint = ''; $Pool.cudaDevice = '' }
            if ($name -eq 'vulkan') { $Pool.nativeVulkanEndpoint = ''; $Pool.vulkanDevice = '' }
        }
    }
    $Pool.identity = "windows:$($Plan.backend):$($Pool.cudaDevice):$($Pool.vulkanDevice):$($Pool.vulkan)"
    $null = Use-DocumentPool $Pool
}

function Test-ExternalLlamaRoute {
    $port = [int]$env:PI_LLAMA_PORT
    $auth = $env:PI_NATIVE_LLAMA_AUTH
    if ($auth -notin @('managed-token','token-file','none')) {
        throw 'Choose managed-token, token-file, or none for the existing server.'
    }
    if ($workspaceManaged) {
        $context = (Invoke-WorkspaceAgent context | Out-String).Trim()
    } else {
        $context = (& docker context show | Out-String).Trim()
    }
    if (-not $context) { throw 'The local Docker context could not be determined.' }
    $hostSocket = (& docker context inspect $context --format '{{.Endpoints.docker.Host}}' | Out-String).Trim()
    if (-not $workspaceManaged -and $env:DOCKER_HOST -and -not $env:DOCKER_CONTEXT) { $hostSocket = $env:DOCKER_HOST }
    if ($hostSocket -notmatch '^npipe:/{2,4}\./pipe/') {
        throw 'Manual native inference requires a local Windows Docker engine.'
    }
    $addresses = @(Get-PrivateWindowsBridgeAddresses)
    if (-not $addresses -or -not (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)) {
        throw 'No private WSL/Docker interface is available for the existing llama-server.'
    }
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    $listenerAddresses = @($listeners | Select-Object -ExpandProperty LocalAddress -Unique)
    $owners = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)
    if ($owners.Count -ne 1) { throw 'The selected port must have a single local listener owner.' }
    $candidates = @($addresses | Where-Object { $_ -in $listenerAddresses })
    if ($auth -eq 'none') {
        if (@($listenerAddresses | Where-Object { $_ -notin ($addresses + @('127.0.0.1','::1')) }).Count) {
            throw 'Tokenless llama-server must listen only on a private WSL/Docker address or loopback. Wildcard and LAN listeners require authentication.'
        }
    } elseif ('0.0.0.0' -in $listenerAddresses) {
        $candidates = $addresses
    }
    if (-not $candidates) { throw 'The existing llama-server must listen on a reachable private WSL/Docker address.' }

    $external = [pscustomobject]@{ok=$true;backend='auto';transport='external-windows';auth=$auth;endpoint='';tokenFile=''}
    if ($auth -eq 'token-file') {
        if (-not $env:PI_NATIVE_LLAMA_TOKEN_FILE) { throw 'Supply the existing server token with -TokenFile.' }
        $file = Get-Item -LiteralPath $env:PI_NATIVE_LLAMA_TOKEN_FILE
        if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $file.Length -gt 4096) {
            throw 'The existing server token must be a small regular file.'
        }
        $external.tokenFile = $file.FullName
    }
    $probeFiles = @(Get-ExternalLlamaFiles $external)
    $lock = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'accelerator-lock.json') -Raw | ConvertFrom-Json
    $routeArgs = @('--host-only','--port',"$port",'--model',$lock.models.gemma.model_alias)
    foreach ($address in $candidates) { $routeArgs += @('--host-ip',$address) }
    # The authenticated tokens are mounted from a private file. No token
    # bytes are passed to Docker or PowerShell command-line arguments.
    New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'accelerator') | Out-Null
    $raw = Invoke-WorkspaceCompose --env-file deployment.env -f compose.yaml @probeFiles `
        run --rm --no-deps -T production inference native-route @routeArgs 2>$null
    $code = $LASTEXITCODE
    $result = $null
    try { $result = ($raw -join "`n") | ConvertFrom-Json } catch { }
    if ($result) {
        $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath 'accelerator/route-probe.json' -Encoding UTF8
    }
    $allowed = @($candidates | ForEach-Object { "http://${_}:$port" })
    if ($code -ne 0 -or -not $result.ok -or $result.endpoint -notin $allowed) {
        throw 'Existing llama-server failed the model, authentication or embedding check. Inspect accelerator/route-probe.json.'
    }
    $after = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    if ($after.Count -ne $listeners.Count -or
        @($after | Where-Object { $_.OwningProcess -ne $owners[0] -or $_.LocalAddress -notin $listenerAddresses }).Count) {
        throw 'The existing listener changed during validation. Try connecting again.'
    }
    $external.endpoint = $result.endpoint
    return $external
}

$candidatePath = $null
$activated = $false
$deploymentLock = $null
$activationAttempted = $false
$previousNative = $null
$previousPlan = $null
$poolCache = Join-Path $PSScriptRoot 'accelerator/pool-vulkan'
$poolMarker = Join-Path $PSScriptRoot 'accelerator/embedding-pool.active'
$newPool = $null
Push-Location $PSScriptRoot
try {
    foreach ($name in @('PLAN','CPU','CUDA','VULKAN','VULKAN_MAIN_KEY','CUDA_DEVICE','VULKAN_DEVICE','PRIMARY_FIT')) {
        [Environment]::SetEnvironmentVariable("PI_EMBED_POOL_$name", $null, 'Process')
    }
    $env:PI_LLAMA_PORT = Get-WorkspaceValue 'PI_LLAMA_PORT'
    if (-not $env:PI_LLAMA_PORT) { $env:PI_LLAMA_PORT = '8769' }
    if ($env:PI_LLAMA_PORT -notmatch '^[1-9][0-9]{0,4}$' -or
        [int]$env:PI_LLAMA_PORT -gt 65535 -or $env:PI_LLAMA_PORT -eq '8770') {
        throw 'PI_LLAMA_PORT must be 1-65535 and must differ from control port 8770'
    }
    if ($composeArgs -contains 'up' -and (Get-WorkspaceValue 'PI_HOST_CA_MODE') -ne 'off') {
        & (Join-Path $PSScriptRoot 'host-trust.ps1')
    }
    if ($composeArgs -contains 'up') {
        & (Join-Path $PSScriptRoot 'registry-preflight.ps1') -Image (Get-WorkspaceValue 'PI_ASSET_IMAGE')
    }
    if ($composeArgs -contains 'down') {
        & (Join-Path $PSScriptRoot 'stop.ps1')
        exit 0
    }
    if ($composeArgs -contains 'up' -or $composeArgs -contains 'restart' -or $composeArgs -contains 'stop') {
        $deploymentLock = Enter-NativeDeploymentLock (Join-Path $PSScriptRoot 'accelerator') -RequestStop:($composeArgs -contains 'stop')
    }
    Initialize-Workspace $composeArgs
    $backend = $env:PI_ACCELERATOR
    if (-not $backend) {
        $line = Get-Content deployment.env | Where-Object { $_ -match '^PI_ACCELERATOR=' } | Select-Object -Last 1
        if ($line) { $backend = $line.Split('=', 2)[1] } else { $backend = 'auto' }
    }
    $model = $env:PI_EMBEDDING_MODEL
    if (-not $model) {
        $line = Get-Content deployment.env | Where-Object { $_ -match '^PI_EMBEDDING_MODEL=' } | Select-Object -Last 1
        if ($line) { $model = $line.Split('=', 2)[1] } else { $model = 'gemma' }
    }
    if (-not $env:PI_GPU_DEVICE) {
        $line = Get-Content deployment.env | Where-Object { $_ -match '^PI_GPU_DEVICE=' } | Select-Object -Last 1
        if ($line) { $env:PI_GPU_DEVICE = $line.Split('=', 2)[1] }
    }
    if ($model -notin @('gemma','gemma-gguf','gemma-torch')) {
        throw "Unknown embedding model '$model'. Use 'gemma' (EmbeddingGemma 2 Q8_0 GGUF, the default) or 'gemma-torch'."
    }
    $requestedBackend = $backend
    $sidecarAuth = Get-WorkspaceValue 'PI_SIDECAR_LLAMA_AUTH'
    if ($sidecarAuth -and $sidecarAuth -notin @('managed-token','none')) {
        throw 'PI_SIDECAR_LLAMA_AUTH must be managed-token or none'
    }
    $strictAccelerator = (Get-WorkspaceValue 'PI_ACCELERATOR_STRICT') -eq '1'
    if ($backend -notin @('auto','cpu','vulkan','cuda')) { throw 'PI_ACCELERATOR must be auto, cpu, vulkan or cuda' }
    $files = @('-f', 'compose.yaml')
    $planPath = Join-Path $PSScriptRoot 'accelerator/plan.json'
    if ($env:PI_NATIVE_LLAMA_CONNECT -eq '1' -and $composeArgs -contains 'up') {
        if ($model -eq 'gemma-torch') { throw 'Connecting llama-server requires the Gemma GGUF profile.' }
        $external = Test-ExternalLlamaRoute
        $files += @(Get-ExternalLlamaFiles $external)
        Invoke-WorkspaceCompose --env-file deployment.env @files @composeArgs
        if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed to start with the existing llama-server.' }
        Write-NativeRuntimeJson $planPath $external
        Remove-InactiveDocumentWorkers $null
        Write-Output 'Connected to the existing llama-server. Its lifecycle is owned by its operator.'
        exit 0
    }
    if ($model -eq 'gemma-torch') {
        # Native PyTorch binding: no llama.cpp runtime, no probing.
        $env:PI_EMBEDDING_MODEL = 'gemma-torch'
        $env:PI_EMBEDDING_DEVICE = 'cpu'
        Invoke-WorkspaceCompose --env-file deployment.env @files @composeArgs
        if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed' }
        if ($composeArgs -contains 'up') { Remove-InactiveDocumentWorkers $null }
        exit 0
    }
    $env:PI_EMBEDDING_MODEL = 'gemma'
    if ($composeArgs -notcontains 'up') {
        $savedBackend = 'cpu'
        $savedPlan = $null
        if (Test-Path -LiteralPath $planPath) {
            $savedPlan = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
            $savedBackend = $savedPlan.backend
        }
        if ($savedPlan.transport -eq 'external-windows') {
            if ($composeArgs -contains 'restart') { throw 'Reconnect the existing llama-server with llama-connect.ps1 to revalidate it before restarting.' }
            $files += @(Get-ExternalLlamaFiles $savedPlan)
        } elseif ($savedBackend -eq 'cuda' -and $savedPlan.transport -eq 'container') {
            $files += @('-f','compose.accelerator.yaml','-f','compose.cuda.yaml')
        } elseif ($savedBackend -eq 'cpu') {
            $files += @('-f','compose.accelerator.yaml','-f','compose.cpu.yaml')
        } else {
            $files += @('-f','compose.windows-gpu.yaml')
            $env:PI_ACCELERATOR = $savedBackend
            $env:PI_GPU_DEVICE = $savedPlan.device
            $env:PI_NATIVE_LLAMA_ENDPOINT = $savedPlan.endpoint
            $env:PI_NATIVE_MEDIA_SLOTS = if ($savedPlan.nativeSlots -eq 2) { '2' } else { '1' }
        }
        if ($savedPlan -and $savedPlan.PSObject.Properties['documentPool'] -and $savedPlan.documentPool) {
            $files += @(Use-DocumentPool $savedPlan.documentPool)
            if ($composeArgs[0] -in @('stop','logs','ps')) { $files += @('--profile','embedding-pool') }
        }
        if ($composeArgs -contains 'restart' -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'accelerator/activation-pending.json'))) {
            throw 'deployment_reconciliation_pending: use platform-start before restarting'
        }
        if ($composeArgs -contains 'restart' -and $savedPlan -and
            -not (Test-ActiveProductionRoutes $savedPlan $savedPlan.documentPool)) {
            throw 'deployment_reconciliation_pending: use platform-start to repair unavailable routes'
        }
        Invoke-WorkspaceCompose --env-file deployment.env @files @composeArgs
        if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed' }
        exit 0
    }
    $cache = Split-Path -Parent $planPath
    $ownershipUnknown = $false
    try { $previousNative = Get-OwnedNativeRuntime $cache }
    catch {
        $ownershipUnknown = $true
        Write-Warning "Native ownership check failed. Preserving the process and using container routes only. $_"
    }
    $beforeActivation = Get-ProductionContainerIds -RetryDelays @(2,5,10)
    if (-not $beforeActivation.known) { throw 'deployment_inspection_failed: Docker state is unknown; native workers preserved' }
    if ($beforeActivation.ids.Count -gt 1) { throw 'deployment_inspection_failed: ambiguous production consumers' }
    $running = $beforeActivation.ids.Count -gt 0
    $pendingPath = Join-Path $cache 'activation-pending.json'
    $activationAttempted = Test-Path -LiteralPath $pendingPath
    if ($activationAttempted) {
        $pending = Get-Content -LiteralPath $pendingPath -Raw | ConvertFrom-Json
        if ($pending.schemaVersion -ne 1) { throw 'deployment_reconciliation_pending: unrecognized pending activation version' }
    }
    $canCalibrate = -not $running
    if ($running -and (Test-Path -LiteralPath $planPath)) {
        $previousPlan = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
    }
    $containerEvidence = Join-Path $cache 'container-probe.json'
    if (Test-Path -LiteralPath $containerEvidence) { Remove-Item -LiteralPath $containerEvidence }
    $reusePrevious = $requestedBackend -eq 'auto' -and $previousPlan -and -not $activationAttempted -and
        (-not $env:PI_GPU_DEVICE -or $env:PI_GPU_DEVICE -eq $previousPlan.device)
    if ($reusePrevious -and $previousPlan.transport -eq 'native-windows') {
        $savedSlots = if ($previousPlan.nativeSlots) { [int]$previousPlan.nativeSlots } else { 1 }
        if ($savedSlots -ne (Get-NativePrimarySlots)) {
            throw 'native_slot_change_requires_stop: run platform-stop before changing PI_NATIVE_PARALLEL'
        }
    }
    if ($reusePrevious -and $previousPlan.transport -eq 'native-windows' -and
        (-not $previousNative -or -not (Test-ActiveProductionRoutes $previousPlan $previousPlan.documentPool))) {
        $reusePrevious = $false
        Write-Warning 'The saved native primary is unavailable. Revalidating the deployment.'
    }
    $containerPlan = $null
    if (-not $reusePrevious) { $containerPlan = Get-ContainerCudaPlan $backend }
    $plan = $null
    if ($reusePrevious) {
        $plan = $previousPlan | ConvertTo-Json -Depth 12 | ConvertFrom-Json
        Write-Output 'Reusing the active embedding plan while production is running.'
    } elseif ($requestedBackend -eq 'cpu') {
        # Explicit CPU never copies the primary pack to the host or probes native GPUs.
        $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container'}
    } elseif ($containerPlan) {
        $plan = $containerPlan
        Write-Output 'Selected CUDA transport: container runtime with the existing host NVIDIA driver'
    } elseif ($sidecarAuth -eq 'none' -or $ownershipUnknown) {
        if ($requestedBackend -ne 'auto' -and -not $ownershipUnknown) {
            throw 'Tokenless inference requires the private managed sidecar. No container GPU validated for the requested backend.'
        }
        $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container'}
        Write-Output 'Using the private CPU sidecar for tokenless inference.'
    } else {
        $candidatePath = Join-Path $cache ([IO.Path]::GetRandomFileName())
        try {
            & (Join-Path $PSScriptRoot 'setup-windows-accelerator.ps1') -Backend $backend -Model 'gemma' -Port ([int]$env:PI_LLAMA_PORT) -PlanPath $candidatePath
            $plan = Get-Content -LiteralPath $candidatePath -Raw | ConvertFrom-Json
        } catch {
            if ($running) { throw }
            Write-Warning "Native GPU setup failed; using the CPU sidecar. $_"
            $nativeFailure = [string]$_
            $failureCode = 'native_setup_failed'
            if ($nativeFailure -match '([a-z_]+):') { $failureCode = $Matches[1] }
            $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container';
                rejections=@(@{backend=$requestedBackend;reason_code=$failureCode})}
        }
    }
    if ($strictAccelerator -and $requestedBackend -in @('cuda','vulkan') -and (-not $plan -or $plan.backend -ne $requestedBackend)) {
        throw "accelerator_strict_unavailable: requested $requestedBackend unavailable; production/indexing was not started; inspect accelerator/probes.json and container-probe.json"
    }
    $gpuCandidate = $null
    if ($plan.backend -in @('cuda','vulkan')) { $gpuCandidate = $plan }
    if ($reusePrevious -and -not $ownershipUnknown -and $previousPlan.PSObject.Properties['documentPool'] -and $previousPlan.documentPool) {
        $oldPool = $previousPlan.documentPool
        if ($oldPool.nativeCudaEndpoint) {
            $gpuCandidate = [pscustomobject]@{ backend='cuda'; transport='native-windows'; endpoint=$oldPool.nativeCudaEndpoint; device=$oldPool.cudaDevice }
        } elseif ($oldPool.cuda -and $oldPool.cuda -ne 'primary') {
            $gpuCandidate = [pscustomobject]@{ backend='cuda'; transport='container'; device=$oldPool.cudaDevice }
        } elseif ($oldPool.nativeVulkanEndpoint) {
            $gpuCandidate = [pscustomobject]@{ backend='vulkan'; transport='native-windows'; endpoint=$oldPool.nativeVulkanEndpoint; device=$oldPool.vulkanDevice }
        }
    }
    if ($backend -eq 'auto' -and $plan.backend -ne 'cpu' -and $canCalibrate) {
        # The GPU works. Measure it against the CPU baseline: a GPU that is
        # not measurably faster is not worth its complexity.
        if ($plan.transport -eq 'container') {
            $gpuMedian = $null
            if (Start-ContainerCudaRuntime $plan) {
                $gpuMedian = Measure-Endpoint "http://embeddings:$($env:PI_LLAMA_PORT)" @('-f','compose.yaml','-f','compose.accelerator.yaml','-f','compose.cuda.yaml')
            }
        } else {
            $env:PI_NATIVE_LLAMA_ENDPOINT = $plan.endpoint
            $gpuMedian = Measure-Endpoint $plan.endpoint @('-f','compose.yaml','-f','compose.windows-gpu.yaml')
        }
        $cpuMedian = Measure-CpuSidecar
        if ($gpuMedian -and $cpuMedian) {
            $measurements = @{ cpu = [double]$cpuMedian; $plan.backend = [double]$gpuMedian }
            $decision = Resolve-PlanWithMeasurements $plan $measurements
            # A small apparent lead is within startup measurement noise.
            # Keep the qualified GPU available for optional document work.
            $clearLead = [double]$cpuMedian -ge 1.15 * [double]$gpuMedian
            if (-not $decision -or -not $decision.ok -or $decision.backend -eq 'cpu' -or -not $clearLead) {
                Write-Output "The $($plan.backend) profile did not show a clear lead over CPU; using CPU for the primary."
                $reason = if ($decision -and $decision.ok -and $decision.backend -ne 'cpu') { 'uncertain_speedup' } else { 'not_faster_than_cpu' }
                Write-Output "Rejected inference candidates: $($plan.backend) ($reason)"
                $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container';
                    measurements=$measurements; rejections=@($plan.rejections | Where-Object { $_ }) + @(@{backend=$plan.backend;reason_code=$reason})}
            } else {
                $plan | Add-Member -NotePropertyName measurements -NotePropertyValue $measurements -Force
                Write-Output "Measured median latency: $($plan.backend)=$gpuMedian, cpu=$cpuMedian"
            }
        } else {
            Write-Warning 'Could not measure both GPU and CPU; using the CPU profile.'
            $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container';
                measurements=@{cpu=$cpuMedian;gpu=$gpuMedian}; rejections=@($plan.rejections | Where-Object { $_ }) + @(@{backend=$plan.backend;reason_code='calibration_unavailable'})}
        }
    }
    if ($plan) {
        $plan | Add-Member -NotePropertyName schemaVersion -NotePropertyValue 2 -Force
        $plan | Add-Member -NotePropertyName requestedBackend -NotePropertyValue $requestedBackend -Force
        $plan | Add-Member -NotePropertyName selectedBackend -NotePropertyValue $plan.backend -Force
        if (-not $plan.transport) { $plan | Add-Member -NotePropertyName transport -NotePropertyValue $(if ($plan.backend -eq 'cpu') { 'container' } else { 'native-windows' }) -Force }
        $containerProbe = Join-Path $PSScriptRoot 'accelerator/container-probe.json'
        if (Test-Path -LiteralPath $containerProbe) {
            $plan | Add-Member -NotePropertyName containerRejection -NotePropertyValue (Get-Content -LiteralPath $containerProbe -Raw | ConvertFrom-Json) -Force
        }
    }
    $files += @(Use-AcceleratorPlan $plan)
    Write-NativeRuntimeJson $pendingPath @{schemaVersion=1; phase='applying'; backend=$plan.backend; transport=$plan.transport; previousProductionIds=@($beforeActivation.ids)}
    $activationAttempted = $true
    if (-not $ownershipUnknown -and $requestedBackend -eq 'auto' -and (-not $strictAccelerator) -and $sidecarAuth -ne 'none' -and
        (Get-WorkspaceValue 'PI_EMBED_MULTI_BACKEND') -ne '0' -and
        (Get-WorkspaceValue 'PI_EMBED_BATCHING') -ne '0') {
        # An Auto GPU plan can start a container CPU worker and a native
        # Vulkan worker. Resolve their common cap before either is launched.
        $workerCount = if ($gpuCandidate -and $gpuCandidate.backend -eq 'cuda') { 2 } else { 1 }
        $env:PI_EMBED_POOL_THREADS = Get-DocumentPoolThreads -WorkerCount $workerCount
        $newPool = New-DocumentPool $plan $gpuCandidate $cache
        if ($newPool) {
            $files += @(Use-DocumentPool $newPool)
            [IO.File]::WriteAllText($poolMarker, '')
            Confirm-DocumentWorkers $plan $newPool $files
        }
    }
    Assert-DeploymentContinuing
    if ($composeArgs -contains '-d' -and $composeArgs -notcontains '--wait') {
        $composeArgs += @('--wait','--wait-timeout','1800')
    }
    $startupFailed = $false
    try {
        Invoke-WorkspaceCompose --env-file deployment.env @files @composeArgs
        $startupFailed = ($LASTEXITCODE -ne 0)
    } catch {
        $startupFailed = $true
    }
    $applied = Get-ProductionContainerIds -RetryDelays @(2,5,10)
    $verified = -not $startupFailed -and $applied.known -and $applied.ids.Count -eq 1 -and
        (Test-ActiveProductionRoutes $plan $newPool)
    Assert-DeploymentContinuing
    if (-not $verified -and
        $applied.known -and -not $running -and -not $strictAccelerator -and
        $plan.backend -eq 'cuda' -and $plan.transport -eq 'container') {
        Write-Warning 'Container CUDA startup failed. Retrying with the managed CPU profile.'
        Clear-DocumentRoutes
        $newPool = $null
        $plan = [pscustomobject]@{ok=$true;backend='cpu';device='none';fit_target_mib=192;transport='container';
            schemaVersion=2;requestedBackend=$requestedBackend;selectedBackend='cpu';
            rejections=@(@{backend='cuda';reason_code='container_start_failed'})}
        $files = @('-f','compose.yaml') + @(Use-AcceleratorPlan $plan)
        Write-NativeRuntimeJson $pendingPath @{schemaVersion=1; phase='cpu-retry'; backend='cpu'; transport='container'; previousProductionIds=@()}
        try {
            Invoke-WorkspaceCompose --env-file deployment.env @files @composeArgs
            $startupFailed = $LASTEXITCODE -ne 0
        } catch { $startupFailed = $true }
        $applied = Get-ProductionContainerIds -RetryDelays @(2,5,10)
        $verified = -not $startupFailed -and $applied.known -and $applied.ids.Count -eq 1 -and
            (Test-ActiveProductionRoutes $plan $newPool)
        Assert-DeploymentContinuing
    }
    if (-not $verified) {
        $observed = $applied
        if ($observed.known -and $previousPlan -and $previousPlan.transport -in @('native-windows','container')) {
            Clear-DocumentRoutes
            $restoreFiles = @('-f','compose.yaml') + @(Use-AcceleratorPlan $previousPlan)
            $previousPool = $previousPlan.documentPool
            $restored = $false
            try {
                if ($previousPool) {
                    $restoreFiles += @(Use-DocumentPool $previousPool)
                    Confirm-DocumentWorkers $previousPlan $previousPool $restoreFiles
                }
                Invoke-WorkspaceCompose --env-file deployment.env @restoreFiles up -d --wait --wait-timeout 60 production | Out-Host
                $restored = ($LASTEXITCODE -eq 0 -and (Test-ActiveProductionRoutes $previousPlan $previousPool))
            } catch { }
            $rollbackConsumer = if ($restored) { Get-ProductionContainerIds -RetryDelays @(2,5,10) }
            if ($restored -and $rollbackConsumer.known -and $rollbackConsumer.ids.Count -eq 1) {
                $previousPlan | Add-Member -NotePropertyName productionContainerId -NotePropertyValue $rollbackConsumer.ids[0] -Force
                Write-NativeRuntimeJson $planPath $previousPlan
                Remove-InactiveDocumentWorkers $previousPool
                if ($previousPlan.transport -eq 'container' -and -not $ownershipUnknown -and -not $previousNative -and
                    -not $previousPool.nativeCudaEndpoint -and -not $previousPool.nativeVulkanEndpoint) {
                    Stop-OwnedNativeRuntime $cache
                }
                Remove-Item -LiteralPath $pendingPath
                throw 'deployment_rolled_back: candidate failed; the previous embedding plan was reapplied'
            }
        } elseif (Undo-FirstProductionActivation $beforeActivation $observed) {
            throw 'deployment_activation_compensated: first activation failed; production stopped and workers preserved for retry or platform-stop'
        }
        throw 'deployment_reconciliation_pending: Compose may have started consumers; native workers preserved. Retry platform-start or run platform-stop after Docker recovers.'
    }
    $confirmed = Get-ProductionContainerIds -RetryDelays @(2,5,10)
    if (-not $confirmed.known -or $confirmed.ids.Count -ne 1 -or $confirmed.ids[0] -ne $applied.ids[0]) {
        throw 'deployment_reconciliation_pending: cannot confirm one production consumer; native workers preserved'
    }
    $plan | Add-Member -NotePropertyName productionContainerId -NotePropertyValue $confirmed.ids[0] -Force
    $plan | Add-Member -NotePropertyName documentPool -NotePropertyValue $newPool -Force
    Write-NativeRuntimeJson $planPath $plan
    $activated = $true
    Remove-Item -LiteralPath $pendingPath
    if (-not $ownershipUnknown -and $plan.transport -eq 'container' -and
        (-not $newPool -or (-not $newPool.nativeCudaEndpoint -and -not $newPool.nativeVulkanEndpoint))) {
        Stop-OwnedNativeRuntime $cache
    }
    Remove-InactiveDocumentWorkers $newPool
} finally {
    if ($candidatePath) {
        if (Test-Path -LiteralPath $candidatePath) { Remove-Item -LiteralPath $candidatePath -Force }
        if (-not $activated -and -not $activationAttempted -and -not $previousNative -and -not $ownershipUnknown) {
            try { Stop-OwnedNativeRuntime $cache }
            catch { Write-Warning 'Candidate runtime could not be retired. Inspect the accelerator identity before retrying.' }
        }
    }
    foreach ($item in Get-ChildItem Env:) {
        if (-not $savedEnvironment.ContainsKey($item.Name)) { [Environment]::SetEnvironmentVariable($item.Name, $null, 'Process') }
    }
    foreach ($key in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
    if ($deploymentLock) { $deploymentLock.Dispose() }
    Pop-Location
}
