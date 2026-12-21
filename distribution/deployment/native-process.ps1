# Short-lived verified native probes. .NET Process owns both asynchronous pipes;
# Start-Process ExitCode caching and PowerShell 5.1 stderr semantics are avoided.
function ConvertTo-NativeArgument([AllowEmptyString()][string]$Value) {
    # Windows CRT argv quoting, including backslashes before quotes/end quotes.
    return '"' + ([regex]::Replace(([regex]::Replace($Value, '(\\*)"', '$1$1\"')), '(\\+)$', '$1$1')) + '"'
}
function Invoke-PinnedNativeProbe {
    param([string]$Executable, [string[]]$Arguments = @('--list-devices'), [int]$TimeoutMs = 15000, [switch]$UseCallerEnvironment, [string]$CancelPath)
    $process = New-Object System.Diagnostics.Process
    $result = @{ok=$false; exit_code=-1; stdout=''; stderr=''; reason='native_probe_start_failed'; pid=$null}
    try {
        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $Executable
        $info.Arguments = (($Arguments | ForEach-Object { ConvertTo-NativeArgument $_ }) -join ' ')
        $info.WorkingDirectory = if ($UseCallerEnvironment) {
            (Get-Location).Path
        } else { Split-Path -Parent $Executable }
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        # Matching DLLs resolve from the isolated verified executable directory;
        # no unverified CUDA toolkit or user-controlled PATH DLLs are needed.
        if (-not $UseCallerEnvironment) {
            $info.EnvironmentVariables['PATH'] = (Split-Path -Parent $Executable) + ';' + $env:SystemRoot + '\System32;' + $env:SystemRoot
        }
        $process.StartInfo = $info
        if (-not $process.Start()) { return [pscustomobject]$result }
        $result.pid = $process.Id
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $cancelled = $false
        while (-not $process.WaitForExit(200)) {
            $cancelled = $CancelPath -and [IO.File]::Exists($CancelPath)
            if ($cancelled -or $timer.ElapsedMilliseconds -ge $TimeoutMs) { break }
        }
        if (-not $process.HasExited) {
            $result.reason = if ($cancelled) { 'deployment_stop_requested' } else { 'native_probe_timeout' }
            $process.Kill()
            $process.WaitForExit(5000) | Out-Null
        } else {
            $result.exit_code = [int]$process.ExitCode
            $result.ok = $true
            $result.reason = $(if ($result.exit_code -eq 0) { 'completed' } else { 'native_probe_exit_nonzero' })
        }
        if ($stdout.Wait(5000)) { $result.stdout = $stdout.Result }
        if ($stderr.Wait(5000)) { $result.stderr = $stderr.Result }
    } catch {
        # Do not expose environment values or exception command strings.
        $result.stderr = 'Native process could not be started or collected.'
    } finally {
        if ($result.pid -and -not $process.HasExited) { $process.Kill(); $process.WaitForExit(5000) | Out-Null }
        $process.Dispose()
    }
    return [pscustomobject]$result
}

function Write-NativeRuntimeJson([string]$Path, $Value) {
    $directory = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    $temporary = Join-Path $directory ([IO.Path]::GetRandomFileName())
    try {
        $json = $Value | ConvertTo-Json -Depth 8
        [IO.File]::WriteAllText($temporary, $json, [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $Path) }
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    }
}

function Get-OwnedNativeRuntime([string]$Cache) {
    $pidFile = Join-Path $Cache 'runtime.pid'
    $identityFile = Join-Path $Cache 'runtime-identity.json'
    $identity = $null
    if (Test-Path -LiteralPath $identityFile -PathType Leaf) {
        $identity = Get-Content -LiteralPath $identityFile -Raw | ConvertFrom-Json
    }
    if (Test-Path -LiteralPath $pidFile) {
        $runtimePid = [int](Get-Content -LiteralPath $pidFile -Raw)
    } elseif ($identity) {
        $runtimePid = [int]$identity.pid
    } else { return }
    if ($runtimePid -le 0) { throw 'native_identity_invalid: saved PID must be positive' }
    try { $process = Get-Process -Id $runtimePid -ErrorAction Stop }
    catch {
        if ($_.CategoryInfo.Category -eq 'ObjectNotFound') { return }
        throw 'native_process_inspection_failed: cannot establish whether the saved PID still exists'
    }
    if (-not $process -or $process.Name -ne 'llama-server') { return }
    if (-not $identity) { throw 'native_identity_missing: no saved identity for live process' }
    if ($process -is [Diagnostics.Process]) {
        try { $null = $process.Handle }
        catch { throw 'native_handle_denied: cannot retain a stable process handle' }
    }
    try { $processPath = $process.Path } catch { $processPath = $null }
    if (-not $processPath) {
        if (-not (Get-Command Get-CimInstance -ErrorAction SilentlyContinue)) {
            throw 'native_path_unavailable: CIM is unavailable'
        }
        try {
            $instance = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $runtimePid" -OperationTimeoutSec 3 -ErrorAction Stop
        } catch { throw 'native_cim_lookup_failed: process inspection denied or unavailable' }
        if (-not $instance -or -not $instance.ExecutablePath -or -not $instance.CreationDate) {
            throw 'native_path_unavailable: CIM returned incomplete ownership information'
        }
        # CIM may round or truncate to microseconds. The saved FileTime must
        # still match the held process exactly before Stop-Process is allowed.
        if ([Math]::Abs($instance.CreationDate.ToFileTimeUtc() - $process.StartTime.ToFileTimeUtc()) -gt 10) {
            throw 'native_cim_identity_mismatch: creation time changed during inspection'
        }
        $processPath = $instance.ExecutablePath
    }
    if ($identity.pid -ne $runtimePid -or -not $identity.executable) {
        throw 'native_identity_invalid: ownership evidence does not match the saved PID'
    }
    $path = [IO.Path]::GetFullPath($processPath)
    if (-not $path.Equals([IO.Path]::GetFullPath($identity.executable), [StringComparison]::OrdinalIgnoreCase)) { return }
    $roots = @($Cache)
    if ($env:LOCALAPPDATA -and [IO.Path]::IsPathRooted($env:LOCALAPPDATA)) {
        $roots += @((Join-Path $env:LOCALAPPDATA 'ProjectExpert/a'), (Join-Path $env:LOCALAPPDATA 'ProjectExpert/c'))
    }
    $allowed = $false
    foreach ($root in $roots) {
        $prefix = [IO.Path]::GetFullPath($root).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
        if ($path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { $allowed = $true; break }
    }
    if (-not $allowed) { throw 'native_root_mismatch: executable is outside the kit runtime roots' }
    $fileTime = $identity.PSObject.Properties['startedFileTime']
    if ($fileTime -and $fileTime.Value) {
        $started = [long]$fileTime.Value
    } else {
        $utc = $identity.PSObject.Properties['startedUtc']
        if (-not $utc -or -not $utc.Value) { throw 'native_identity_invalid: missing process creation time' }
        $stamp = $utc.Value
        if ($stamp -isnot [DateTime]) {
            $stamp = [DateTime]::Parse([string]$stamp, [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]::RoundtripKind)
        }
        $started = $stamp.ToFileTimeUtc()
    }
    if ($started -eq $process.StartTime.ToFileTimeUtc()) { return $process }
}

function Stop-OwnedNativeRuntime([string]$Cache) {
    $process = Get-OwnedNativeRuntime $Cache
    if ($process) { Stop-Process -InputObject $process -ErrorAction Stop }
    foreach ($name in @('runtime.pid','runtime-identity.json')) {
        $path = Join-Path $Cache $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
    }
}
function Get-PrivateWindowsBridgeAddresses {
    if (-not (Get-Command Get-NetIPAddress -ErrorAction SilentlyContinue)) { return }
    Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue |
        Where-Object { $_.InterfaceAlias -match '^vEthernet \((?:WSL|Docker|Rancher|Default Switch\)$)' -and
            $_.IPAddress -match '^(?:10\.|172\.(?:1[6-9]|2[0-9]|3[01])\.|192\.168\.)' } |
        Select-Object -ExpandProperty IPAddress -Unique -First 8
}

function Enter-NativeDeploymentLock([string]$Cache, [switch]$RequestStop) {
    [IO.Directory]::CreateDirectory($Cache) | Out-Null
    $signal = $null
    $timer = [Diagnostics.Stopwatch]::StartNew()
    try {
        while ($true) {
            try {
                return [IO.File]::Open((Join-Path $Cache 'deployment.lock'),
                    [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
            } catch [IO.IOException] {
                if (-not $RequestStop -or $timer.Elapsed.TotalSeconds -ge 60) {
                    throw 'deployment_busy: another launcher is reconciling this kit'
                }
                # Only the waiter owns the signal. DeleteOnClose also clears
                # it if that launcher is killed while waiting for the lock.
                if (-not $signal) {
                    $signal = [IO.FileStream]::new((Join-Path $Cache 'stop.requested'),
                        [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::Read,
                        4096, [IO.FileOptions]::DeleteOnClose)
                }
                Start-Sleep -Milliseconds 200
            }
        }
    } finally {
        if ($signal) { $signal.Dispose() }
    }
}
