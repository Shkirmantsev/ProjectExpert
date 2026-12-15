# Stop containers and only the native accelerator started by this kit.
param([switch]$KeepWorkspaceSupervisor, [switch]$WorkspacePrepared, [switch]$Backup)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'workspace.ps1')
. (Join-Path $PSScriptRoot 'native-process.ps1')
$deploymentLock = $null
Push-Location $PSScriptRoot
try {
    # The complete service topology is used so every service of the
    # deployment is stopped. Orphans are never removed automatically: an
    # unrelated container in the same project must stay visible.
    $cache = Join-Path $PSScriptRoot 'accelerator'
    $deploymentLock = Enter-NativeDeploymentLock $cache -RequestStop
    $poolCache = Join-Path $cache 'pool-vulkan'
    if (-not $KeepWorkspaceSupervisor -and -not $WorkspacePrepared) { if ($Backup) { Initialize-Workspace @('down','backup') } else { Initialize-Workspace @('down') } }
    $files = @('-f','compose.yaml','-f','compose.accelerator.yaml',
        '-f','compose.embedding-pool.yaml','--profile','embedding-pool')
    Invoke-WorkspaceCompose --env-file deployment.env @files down
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop application containers' }
    $cleanupFailed = $false
    foreach ($runtimeCache in @($cache, $poolCache)) {
        try { Stop-OwnedNativeRuntime $runtimeCache }
        catch { $cleanupFailed = $true; Write-Warning "Containers stopped; native cleanup needs attention: $_" }
    }
    if ($cleanupFailed) { throw 'native_cleanup_pending: unable to verify or retire all native workers' }
    $pending = Join-Path $cache 'activation-pending.json'
    if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending }
    $marker = Join-Path $cache 'embedding-pool.active'
    if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker }
} finally {
    if ($deploymentLock) { $deploymentLock.Dispose() }
    Pop-Location
}
