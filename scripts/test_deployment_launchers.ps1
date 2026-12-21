# Exercise Windows launchers with a controlled Docker boundary on Windows CI.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$temp = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $temp | Out-Null
$global:Calls = New-Object 'System.Collections.Generic.List[string]'
$global:StartExit = 0
$global:ComposeModel = $null
$global:ComposeDevice = $null
$global:PoolFixture = $false
$global:ReplacementFails = $false
$global:WorkerStopFails = $false
$global:FixtureRunning = $false
$global:RouteFails = $false
function global:docker {
    $commandLine = $args -join ' '
    $global:Calls.Add($commandLine)
    $global:LASTEXITCODE = 0
    if ($commandLine -match 'compose.windows-gpu.yaml config$') { $global:RenderedSlots = $env:PI_NATIVE_MEDIA_SLOTS }
    if ($commandLine -match '^compose .* port production 8765$') {
        # The published port differs from the configured URL printed by start.ps1.
        return '0.0.0.0:9123'
    }
    if ($global:PoolFixture -and $commandLine -match 'inference benchmark') {
        # This scenario expects CUDA to be primary. Give it a clear lead.
        if ($commandLine -match 'compose.cuda.yaml') { return '{"median_ms":5}' }
        return '{"median_ms":10}'
    }
    if ($global:PoolFixture -and $commandLine -match 'inference plan') {
        return '{"ok":true,"backend":"cuda","device":"CUDA0","fit_target_mib":192}'
    }
    if ($commandLine -match 'ps --status running -q production$') {
        if ($global:FixtureRunning -or $global:ReplacementFails) { 'a' * 64 }
        return
    }
    if ($commandLine -match 'exec -T production python') {
        if ($global:RouteFails) { $global:LASTEXITCODE = 9 }
        return
    }
    if ($commandLine -match ' (stop production|down)$') { $global:FixtureRunning = $false }
    if ($commandLine -match '--pull never| embeddings$') { return }
    if ($global:ReplacementFails -and $commandLine -match 'compose.embedding-pool.*up -d --wait') {
        $global:ReplacementFails = $false
        $global:LASTEXITCODE = 7
        return
    }
    if ($global:WorkerStopFails -and $commandLine -match 'stop embedding-cpu') {
        $global:LASTEXITCODE = 8
        return
    }
    if ($commandLine -match 'up -d') {
        $global:LASTEXITCODE = $global:StartExit
        if (-not $global:StartExit) { $global:FixtureRunning = $true }
        $global:ComposeModel = $env:PI_EMBEDDING_MODEL
        $global:ComposeDevice = $env:PI_EMBEDDING_DEVICE
    }
}
function global:Invoke-WebRequest { return @{ StatusCode = 200 } }
# This fixture mocks Docker only; managed helpers have their own packaged tests.
$previousWorkspaceMode = $env:PI_WORKSPACE_MODE
$previousHostCA = $env:PI_HOST_CA_MODE
$env:PI_WORKSPACE_MODE = 'bind'
$env:PI_HOST_CA_MODE = 'off'
$env:PI_OPEN_BROWSER = '0'
$env:PI_ACCELERATOR = 'cpu'
$env:PI_EMBEDDING_MODEL = 'gemma'
try {
    Get-ChildItem (Join-Path $repo 'distribution/deployment') -Filter '*.ps1' | ForEach-Object {
        $parseErrors = $null
        $tokens = $null
        [System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$tokens, [ref]$parseErrors) | Out-Null
        if ($parseErrors.Count) { throw ($parseErrors | Out-String) }
    }
    Copy-Item (Join-Path $repo 'distribution/deployment/*') $temp
    # Exercise process identity independently of real hardware or host processes.
    . (Join-Path $temp 'native-process.ps1')
    $savedAppData = $env:LOCALAPPDATA
    $env:LOCALAPPDATA = Join-Path $temp 'fixture-profile'
    $nativeCache = Join-Path $temp 'fixture-accelerator'
    New-Item -ItemType Directory -Path $nativeCache | Out-Null
    $nativePath = Join-Path $env:LOCALAPPDATA 'ProjectExpert/a/123/windows/vulkan/llama-server.exe'
    $started = [DateTime]::SpecifyKind([DateTime]::new(2026, 12, 4), [DateTimeKind]::Utc)
    $global:fixtureProcess = [pscustomobject]@{Id=58123;Name='llama-server';Path=$nativePath;StartTime=$started}
    function global:Get-Process($Id) { return $global:fixtureProcess }
    function global:Stop-Process($InputObject) { $global:stoppedNative = $InputObject.Id }
    try {
        $pidFile = Join-Path $nativeCache 'runtime.pid'
        $identityFile = Join-Path $nativeCache 'runtime-identity.json'
        '58123' | Set-Content -LiteralPath $pidFile
        @{pid=58123;executable=$nativePath;startedUtc=$started.ToString('o')} |
            ConvertTo-Json | Set-Content -LiteralPath $identityFile
        Stop-OwnedNativeRuntime $nativeCache
        if ($global:stoppedNative -ne 58123 -or (Test-Path $pidFile) -or (Test-Path $identityFile)) {
            throw 'Legacy owned Vulkan process did not stop and clean up its identity'
        }
        $global:stoppedNative = $null
        '58123' | Set-Content -LiteralPath $pidFile
        @{pid=58123;executable=$nativePath;startedFileTime=[string]$started.ToFileTimeUtc()} |
            ConvertTo-Json | Set-Content -LiteralPath $identityFile
        Remove-Item -LiteralPath $pidFile
        Stop-OwnedNativeRuntime $nativeCache
        if ($global:stoppedNative -ne 58123 -or (Test-Path -LiteralPath $identityFile)) {
            throw 'The atomic native identity could not recover a missing legacy PID marker'
        }
        $global:stoppedNative = $null
        '58123' | Set-Content -LiteralPath $pidFile
        @{pid=58123;executable=$nativePath;startedFileTime=[string]$started.ToFileTimeUtc()} |
            ConvertTo-Json | Set-Content -LiteralPath $identityFile
        $global:fixtureProcess.Path = $null
        function global:Get-CimInstance { throw 'denied' }
        $denied = $false
        try { Stop-OwnedNativeRuntime $nativeCache } catch { $denied = "$_" -match 'native_cim_lookup_failed' }
        if (-not $denied -or $global:stoppedNative -or -not (Test-Path $identityFile)) { throw 'CIM denial lost ownership evidence' }
        function global:Get-CimInstance { [pscustomobject]@{ExecutablePath=$nativePath;CreationDate=$started.AddTicks(7)} }
        if (-not (Get-OwnedNativeRuntime $nativeCache)) { throw 'Rounded CIM timestamp rejected' }
        Remove-Item Function:\Get-CimInstance
        $global:fixtureProcess.Path = $nativePath
        $global:fixtureProcess.StartTime = $started.AddSeconds(1)
        Stop-OwnedNativeRuntime $nativeCache
        if ($null -ne $global:stoppedNative -or (Test-Path $pidFile) -or (Test-Path $identityFile)) {
            throw 'A recycled PID was signaled or its obsolete identity was left behind'
        }
    } finally {
        Remove-Item Function:\Get-Process,Function:\Stop-Process
        Remove-Variable -Name fixtureProcess,stoppedNative -Scope Global -ErrorAction SilentlyContinue
        $env:LOCALAPPDATA = $savedAppData
    }
    $global:RouteFails = $true
    foreach ($attempt in 1,2) {
        $compensated = $false
        try { & (Join-Path $temp 'start.ps1') } catch { $compensated = "$_" -match 'deployment_activation_compensated' }
        if (-not $compensated -or $global:FixtureRunning -or
            -not (Test-Path (Join-Path $temp 'accelerator/activation-pending.json'))) {
            throw "Failed first activation did not converge on attempt $attempt"
        }
    }
    $global:RouteFails = $false
    & (Join-Path $temp 'start.ps1')
    if (-not ($global:Calls -match 'compose --env-file deployment.env .*up -d --wait --wait-timeout 1800')) {
        throw 'Bundle launcher did not wait for readiness'
    }
    $global:OpenedBrowserUrl = $null
    function global:Start-Process([string]$FilePath) { $global:OpenedBrowserUrl = $FilePath }
    $env:PI_OPEN_BROWSER = '1'
    & (Join-Path $temp 'start.ps1')
    if ($global:OpenedBrowserUrl -cne 'http://localhost:9123/') {
        throw "Expected browser to open the published Compose URL, got '$global:OpenedBrowserUrl'"
    }
    $env:PI_OPEN_BROWSER = '0'
    Remove-Item Function:\Start-Process
    # Model selection must survive the Windows wrapper into native setup.
    $setupPath = Join-Path $temp 'setup-windows-accelerator.ps1'
    Set-Content -LiteralPath $setupPath -Value @'
param($Backend,$Model,$Port,$PlanPath)
$global:SelectedAccelerator = "$Backend/$Model"
$cache = Join-Path $PSScriptRoot 'accelerator'
New-Item -ItemType Directory -Force -Path $cache | Out-Null
@{ok=$true; backend=$Backend; device='GPU0'; fit_target_mib=192; nativeSlots=2} | ConvertTo-Json | Set-Content -LiteralPath $PlanPath
'@
    foreach ($model in @('gemma','gemma-gguf')) {
        foreach ($backend in @('vulkan','cuda')) {
            $env:PI_EMBEDDING_MODEL = $model
            $env:PI_ACCELERATOR = $backend
            & (Join-Path $temp 'start.ps1')
            & (Join-Path $temp 'compose.ps1') config
            if ($global:RenderedSlots -ne '2') { throw 'Saved native slot count was lost in config' }
            if ($global:SelectedAccelerator -ne "$backend/gemma") { throw 'Windows selected the wrong GPU model' }
            if ($global:ComposeModel -ne 'gemma') { throw 'Container and native runtime models differ' }
            if ($env:PI_EMBEDDING_MODEL -ne $model -or $env:PI_ACCELERATOR -ne $backend) { throw 'Launcher changed the parent model/backend preference' }
        }
    }
    $env:PI_ACCELERATOR = 'cpu'
    $env:PI_EMBEDDING_MODEL = 'gemma'
    $global:SelectedAccelerator = 'not-called'
    & (Join-Path $temp 'start.ps1')
    if ($global:SelectedAccelerator -ne 'not-called') { throw 'Explicit CPU needlessly invoked native asset extraction/probing' }
    if ($global:ComposeDevice -ne 'cpu') { throw 'Explicit Gemma CPU selection was lost' }
    $global:SelectedAccelerator = 'not-called'
    & (Join-Path $temp 'compose.ps1') config
    if ($global:SelectedAccelerator -ne 'not-called') { throw 'config unexpectedly started GPU setup' }
    $global:StartExit = 7
    $failed = $false
    try { & (Join-Path $temp 'start.ps1') } catch { $failed = $true }
    if (-not $failed) { throw 'Bundle launcher ignored startup failure' }
    $global:StartExit = 0
    @'
function Get-ContainerCudaPlan($RequestedBackend) {
    $cache = Join-Path $PSScriptRoot 'accelerator'
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    [IO.File]::WriteAllText((Join-Path $cache 'devices-cuda.txt'), '  CUDA0: NVIDIA GeForce')
    return [pscustomobject]@{ok=$true;backend='cuda';device='CUDA0';fit_target_mib=192;transport='container';rejections=@()}
}
function Start-ContainerCudaRuntime($Plan) { return $true }
'@ | Set-Content -LiteralPath (Join-Path $temp 'container-cuda.ps1')
    @'
param($Backend, [switch]$PoolWorker, $Port, $PlanPath)
if ($Backend -ne 'vulkan' -or -not $PoolWorker -or $Port -ne 8771) { throw 'Wrong worker request' }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PlanPath) | Out-Null
@{backend='vulkan'; device='Vulkan1'; endpoint="http://172.20.0.1:$Port"; embeddingSmoke=@{ok=$true}} |
    ConvertTo-Json | Set-Content -LiteralPath $PlanPath
'@ | Set-Content -LiteralPath $setupPath
    & (Join-Path $temp 'stop.ps1')
    $global:PoolFixture = $true
    $env:PI_ACCELERATOR = 'auto'
    & (Join-Path $temp 'start.ps1')
    $poolPlan = (Get-Content -LiteralPath (Join-Path $temp 'accelerator/plan.json') -Raw | ConvertFrom-Json).documentPool
    if ($poolPlan.cuda -ne 'primary' -or $poolPlan.vulkan -ne 'http://172.20.0.1:8771' -or
        $poolPlan.cpu -ne 'http://embedding-cpu:8769') {
        throw 'Auto did not publish independent CPU, CUDA and native Vulkan routes.'
    }
    if (-not ($global:Calls -match 'compose.embedding-pool-native.yaml.*up -d --wait --wait-timeout 60 --pull never embedding-cpu$')) {
        throw 'The Windows native Vulkan plan must start only the optional CPU container.'
    }
    $global:Calls.Clear()
    $global:ReplacementFails = $true
    $restored = $false
    try { & (Join-Path $temp 'start.ps1') } catch {
        $restored = "$_" -match 'previous embedding plan was reapplied'
    }
    if (-not $restored -or -not (Test-Path -LiteralPath (Join-Path $temp 'accelerator/embedding-pool.active')) -or
        ($global:Calls -match 'stop .*embedding-cpu') -or
        -not ($global:Calls -match 'compose.embedding-pool-native.yaml up -d --wait')) {
        throw 'Rollback removed a worker still used by the last active plan'
    }
    & (Join-Path $temp 'stop.ps1')
    if (-not ($global:Calls -match 'compose.embedding-pool.yaml.*--profile embedding-pool down$')) {
        throw 'Stopping the kit did not address optional worker containers.'
    }
    foreach ($stopFails in @($false, $true)) {
        $planPath = Join-Path $temp 'accelerator/plan.json'
        $marker = Join-Path $temp 'accelerator/embedding-pool.active'
        # Simulate the last active plan from before optional workers existed.
        $oldPlan = '{"ok":true,"backend":"cuda","device":"CUDA0","fit_target_mib":192,"transport":"container"}'
        [IO.File]::WriteAllText($planPath, $oldPlan)
        $global:Calls.Clear()
        $poolCache = Join-Path $temp 'accelerator/pool-vulkan'
        $identity = Join-Path $poolCache 'runtime-identity.json'
        $exe = Join-Path $poolCache 'llama-server.exe'
        $global:fixtureProcess = [pscustomobject]@{Id=58123;Name='llama-server';Path=$exe;StartTime=$started}
        $global:stoppedNative = $null
        function global:Get-Process($Id) { return $global:fixtureProcess }
        function global:Stop-Process($InputObject) { $global:stoppedNative = $InputObject.Id }
        @{pid=58123;executable=$exe;startedFileTime=[string]$started.ToFileTimeUtc()} |
            ConvertTo-Json | Set-Content -LiteralPath $identity
        $global:ReplacementFails = $true
        $global:WorkerStopFails = $stopFails
        $restored = $false
        try { & (Join-Path $temp 'start.ps1') } catch {
            $restored = "$_" -match 'previous embedding plan was reapplied'
        }
        $rollback = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
        if (-not $restored -or $rollback.backend -ne 'cuda' -or $rollback.documentPool -or
            $rollback.productionContainerId -ne ('a' * 64)) {
            throw 'The failed replacement did not retain the last active plan'
        }
        $stop = @($global:Calls -match 'stop embedding-cpu')
        $restore = @($global:Calls -match 'compose.cuda.yaml up -d --wait')
        if ($stop.Count -ne 1 -or $restore.Count -ne 1 -or
            $global:Calls.IndexOf($stop[0]) -le $global:Calls.IndexOf($restore[0]) -or
            (Test-Path -LiteralPath $marker) -ne $stopFails -or $global:stoppedNative -ne 58123 -or
            (Test-Path -LiteralPath $identity)) {
            throw 'Rollback left a candidate pool active or retired its workers before restoring production'
        }
    }
    Remove-Item Function:\Get-Process,Function:\Stop-Process
    Remove-Variable -Name fixtureProcess,stoppedNative -Scope Global -ErrorAction SilentlyContinue
    $global:WorkerStopFails = $false
    $global:PoolFixture = $false
    & (Join-Path $repo 'scripts/Start-ProjectIntelligence.ps1') start -Target $temp -NoBrowser
    if (-not ($global:Calls -match '^compose --profile production up -d$')) {
        throw 'Source launcher failed to invoke docker compose as separate arguments'
    }
    $global:StartExit = 7
    $failed = $false
    try { & (Join-Path $repo 'scripts/Start-ProjectIntelligence.ps1') start -Target $temp -NoBrowser } catch { $failed = $true }
    if (-not $failed) { throw 'Source launcher ignored startup failure' }
    # Expected failure assertions leave a nonzero native exit code behind.
    # GitHub's PowerShell wrapper uses LASTEXITCODE even after caught errors.
    $global:LASTEXITCODE = 0
    Write-Host 'PASS: Windows PowerShell launcher defaults, command invocation, readiness and failure propagation'
} finally {
    $env:PI_WORKSPACE_MODE = $previousWorkspaceMode
    $env:PI_HOST_CA_MODE = $previousHostCA
    Remove-Item -Recurse -Force $temp
    Remove-Item Function:\docker
    Remove-Item Function:\Invoke-WebRequest
    Remove-Item Function:\Start-Process -ErrorAction SilentlyContinue
}
