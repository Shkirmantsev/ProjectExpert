param(
    [ValidateSet('Test', 'Legacy', 'FileTime', 'Stop')]
    [string]$Mode = 'Test',
    [string]$Cache,
    [int]$RuntimePid
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../distribution/deployment/native-process.ps1')

if ($Mode -eq 'Stop') {
    Stop-OwnedNativeRuntime $Cache
    return
}
if ($Mode -in @('Legacy', 'FileTime')) {
    $process = Get-Process -Id $RuntimePid
    $identity = @{pid=$RuntimePid;executable=$process.Path}
    if ($Mode -eq 'Legacy') {
        $identity.startedUtc = $process.StartTime.ToUniversalTime().ToString('o')
    } else {
        $identity.startedFileTime = [string]$process.StartTime.ToFileTimeUtc()
    }
    Write-NativeRuntimeJson (Join-Path $Cache 'runtime-identity.json') $identity
    $RuntimePid | Set-Content -LiteralPath (Join-Path $Cache 'runtime.pid')
    return
}
$previous = $env:LOCALAPPDATA
$temporary = Join-Path ([IO.Path]::GetTempPath()) ('pi-process-' + [Guid]::NewGuid())
$env:LOCALAPPDATA = $temporary
try {
    $lockCache = Join-Path $temporary 'lock-fixture'
    $firstLock = Enter-NativeDeploymentLock $lockCache
    try {
        $blocked = $false
        try { $otherLock = Enter-NativeDeploymentLock $lockCache; $otherLock.Dispose() }
        catch { $blocked = $_.Exception.Message -like 'deployment_busy:*' }
        if (-not $blocked) { throw 'Concurrent lifecycle operation acquired the same kit lock' }
    } finally { $firstLock.Dispose() }
    $nextLock = Enter-NativeDeploymentLock $lockCache
    $nextLock.Dispose()
    $signal = Join-Path $lockCache 'stop.requested'
    [IO.File]::WriteAllText($signal, '')
    $probe = Invoke-PinnedNativeProbe -Executable (Join-Path $env:SystemRoot 'System32/ping.exe') -Arguments @('-t','127.0.0.1') -TimeoutMs 5000 -CancelPath $signal
    if ($probe.reason -ne 'deployment_stop_requested') { throw 'Managed stop could not interrupt an active wait' }
    Remove-Item -LiteralPath $signal
    foreach ($case in @(@{root='a'; mode='Legacy'}, @{root='c'; mode='FileTime'})) {
        $directory = Join-Path $temporary ('ProjectExpert/' + $case.root + '/fixture')
        $cache = Join-Path $temporary 'kit'
        New-Item -ItemType Directory -Force -Path $directory, $cache | Out-Null
        $exe = Join-Path $directory 'llama-server.exe'
        Copy-Item (Join-Path $env:SystemRoot 'System32/ping.exe') $exe
        $process = Start-Process -FilePath $exe -ArgumentList '-t', '127.0.0.1' -WindowStyle Hidden -PassThru
        try {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Mode $case.mode -Cache $cache -RuntimePid $process.Id
            if ($LASTEXITCODE -ne 0) { throw 'PowerShell 5.1 failed to write native ownership evidence' }
            & pwsh.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Mode Stop -Cache $cache
            if ($LASTEXITCODE -ne 0 -or -not $process.WaitForExit(5000)) { throw 'PowerShell 7 failed to stop the owned process' }
            if ((Test-Path (Join-Path $cache 'runtime.pid')) -or (Test-Path (Join-Path $cache 'runtime-identity.json'))) {
                throw 'Native process ownership evidence was left behind'
            }
        } finally {
            if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(5000) }
            $process.Dispose()
        }
    }
} finally {
    $env:LOCALAPPDATA = $previous
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Recurse -Force }
}
Write-Output 'PASS: cross-shell native process ownership in both short cache roots'
