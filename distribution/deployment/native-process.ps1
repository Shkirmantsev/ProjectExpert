# Short-lived verified native probes. .NET Process owns both asynchronous pipes;
# Start-Process ExitCode caching and PowerShell 5.1 stderr semantics are avoided.
function ConvertTo-NativeArgument([AllowEmptyString()][string]$Value) {
    # Windows CRT argv quoting, including backslashes before quotes/end quotes.
    return '"' + ([regex]::Replace(([regex]::Replace($Value, '(\\*)"', '$1$1\"')), '(\\+)$', '$1$1')) + '"'
}
function Invoke-PinnedNativeProbe {
    param([string]$Executable, [string[]]$Arguments = @('--list-devices'), [int]$TimeoutMs = 15000)
    $process = New-Object System.Diagnostics.Process
    $result = @{ok=$false; exit_code=-1; stdout=''; stderr=''; reason='native_probe_start_failed'; pid=$null}
    try {
        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $Executable
        $info.Arguments = (($Arguments | ForEach-Object { ConvertTo-NativeArgument $_ }) -join ' ')
        $info.WorkingDirectory = Split-Path -Parent $Executable
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        # Matching DLLs resolve from the isolated verified executable directory;
        # no unverified CUDA toolkit or user-controlled PATH DLLs are needed.
        $info.EnvironmentVariables['PATH'] = (Split-Path -Parent $Executable) + ';' + $env:SystemRoot + '\System32;' + $env:SystemRoot
        $process.StartInfo = $info
        if (-not $process.Start()) { return [pscustomobject]$result }
        $result.pid = $process.Id
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutMs)) {
            $result.reason = 'native_probe_timeout'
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
    $process = Get-Process -Id $runtimePid -ErrorAction SilentlyContinue
    if (-not $process -or $process.Name -ne 'llama-server') { return }
    if ($process -is [Diagnostics.Process]) { $null = $process.Handle }
    if (-not $process.Path -or -not $identity) {
        throw 'native_identity_unavailable: cannot verify process ownership'
    }
    if ($identity.pid -ne $runtimePid -or -not $identity.executable) {
        throw 'native_identity_invalid: ownership evidence does not match the saved PID'
    }
    $path = [IO.Path]::GetFullPath($process.Path)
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
    if (-not $allowed) { throw 'native_identity_unavailable: executable is outside the kit runtime roots' }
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
        Where-Object { $_.InterfaceAlias -match '^vEthernet \((?:WSL|Docker|Rancher)' -and
            $_.IPAddress -match '^(?:10\.|172\.(?:1[6-9]|2[0-9]|3[01])\.|192\.168\.)' } |
        Select-Object -ExpandProperty IPAddress -Unique -First 8
}
