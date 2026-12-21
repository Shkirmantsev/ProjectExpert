# Exercise the real slot and compensation helpers without Docker or a GPU.
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '../distribution/deployment'
$temporary = Join-Path ([IO.Path]::GetTempPath()) ('pi-recovery-' + [Guid]::NewGuid())
$oldSlots = $env:PI_NATIVE_PARALLEL
$oldThreads = $env:PI_EMBED_POOL_THREADS
$oldTarget = $env:PI_CPU_TARGET_PERCENT
try {
    New-Item -ItemType Directory $temporary | Out-Null
    Copy-Item (Join-Path $root 'workspace.ps1') $temporary
    [IO.File]::WriteAllText((Join-Path $temporary 'deployment.env'), "PI_WORKSPACE_MODE=bind")
    . (Join-Path $temporary 'workspace.ps1')
    $env:PI_NATIVE_PARALLEL = '2'
    if ((Get-NativePrimarySlots) -ne 2) { throw 'Primary slot override not honored' }
    $base = @('--ctx-size','4096','--parallel','1','--no-mmproj-offload')
    $scaled = @(Set-NativeSlotArguments $base 2)
    if (($scaled -join ' ') -ne '--ctx-size 8192 --parallel 2 --no-mmproj-offload') { throw 'Context per slot was not preserved' }
    if ($base[1] -ne '4096' -or ($base -join ' ') -ne ((Set-NativeSlotArguments $base 1) -join ' ')) {
        throw 'Default slot options changed'
    }
    $env:PI_NATIVE_PARALLEL = '3'
    $invalid = $false
    try { Get-NativePrimarySlots } catch { $invalid = $true }
    if (-not $invalid) { throw 'Unsupported slot count accepted' }

    $capacity = [Environment]::ProcessorCount
    $env:PI_EMBED_POOL_THREADS = [string]$capacity
    $env:PI_CPU_TARGET_PERCENT = '90'
    $expectedBudget = [Math]::Max(1, [Math]::Floor($capacity * 90 / 200))
    if ([int](Get-DocumentPoolThreads -WorkerCount 2) -ne $expectedBudget) {
        throw 'Two optional workers did not share the thread ceiling'
    }

    $script:probeCodes = [System.Collections.Generic.Queue[int]]::new()
    $script:probeCodes.Enqueue(1)
    $script:probeCodes.Enqueue(0)
    $script:retryCalls = 0
    function Assert-DeploymentContinuing {}
    function Start-Sleep { param([int]$Seconds) }
    function Invoke-PinnedNativeProbe {
        $script:retryCalls++
        $code = $script:probeCodes.Dequeue()
        [pscustomobject]@{
            exit_code=$code; stdout=''
            stderr=$(if ($code) { 'failed to connect to the backend: timed out dialing Hyper-V socket' } else { '' })
        }
    }
    if ((Invoke-WorkspaceWaitProbe @{} $true).exit_code -ne 0 -or $script:retryCalls -ne 2) {
        throw 'Retryable Hyper-V backend failure did not recover'
    }
    $script:probeCodes.Enqueue(1)
    if ((Invoke-WorkspaceWaitProbe @{} $false).exit_code -ne 1 -or $script:retryCalls -ne 3) {
        throw 'A non-idempotent startup was retried'
    }

    $script:fixtureId = 'a' * 64
    $script:unknownDaemon = $false
    $script:stopCount = 0
    function Invoke-WorkspaceCompose {
        if ($args -contains 'ps') {
            if ($script:unknownDaemon) { $global:LASTEXITCODE = 1; return }
            $global:LASTEXITCODE = 0
            if ($script:fixtureId) { $script:fixtureId }
        } elseif ($args -contains 'stop') {
            if ($args[-1] -ne 'production' -or $args -contains 'down') { throw 'Compensation exceeded production scope' }
            $script:fixtureId = $null
            $script:stopCount++
            $global:LASTEXITCODE = 0
        } else { throw 'Unexpected Compose call' }
    }
    $empty = [pscustomobject]@{ known=$true; ids=@() }
    $after = Get-ProductionContainerIds
    if (-not (Undo-FirstProductionActivation $empty $after) -or $script:stopCount -ne 1) {
        throw 'Known partial first activation was not compensated'
    }
    if (Undo-FirstProductionActivation $empty $empty) { throw 'Empty observations cannot prove compensation' }
    if ((Get-ProductionContainerIds).ids.Count) { throw 'Stopped production counted as a running consumer' }
    if (Undo-FirstProductionActivation $after $after) { throw 'Prior production was eligible for compensation' }
    $script:fixtureId = 'b' * 64
    if (Undo-FirstProductionActivation $empty $after) { throw 'Changed consumer was eligible for compensation' }
    $script:unknownDaemon = $true
    if ((Get-ProductionContainerIds).known -or (Undo-FirstProductionActivation $empty $after) -or $script:stopCount -ne 1) {
        throw 'Unavailable daemon allowed a mutating recovery'
    }
} finally {
    $env:PI_NATIVE_PARALLEL = $oldSlots
    $env:PI_EMBED_POOL_THREADS = $oldThreads
    $env:PI_CPU_TARGET_PERCENT = $oldTarget
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Recurse -Force }
}
Write-Output 'PASS: slot validation and first activation compensation'
$global:LASTEXITCODE = 0
