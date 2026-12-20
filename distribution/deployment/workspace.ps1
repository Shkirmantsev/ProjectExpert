# Dot source from kit launchers. Read dotenv as text; never Invoke-Expression.
function Get-WorkspaceValue([string]$Name) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    foreach ($line in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'deployment.env') -Encoding UTF8) {
        if ($line.StartsWith($Name + '=')) { $value = $line.Substring($Name.Length + 1).TrimEnd("`r") }
    }
    if ($value -and $value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) { $value = $value.Substring(1, $value.Length - 2) }
    if (-not $value -and $Name -eq 'PI_IMAGE') {
        $releasePath = Join-Path $PSScriptRoot 'asset-release.json'
        if (Test-Path -LiteralPath $releasePath) {
            $release = Get-Content -LiteralPath $releasePath -Raw | ConvertFrom-Json
            if ($release.schema_version -eq 1 -and $release.release_status -eq 'verified' -and
                $release.application_image -cmatch '^ghcr\.io/shkirmantsev/project-intelligence@sha256:[0-9a-f]{64}$') {
                $value = $release.application_image
            }
        }
    }
    return $value
}
$workspaceMode = Get-WorkspaceValue 'PI_WORKSPACE_MODE'
if (-not $workspaceMode) { $workspaceMode = 'auto' }
if ($workspaceMode -notin @('auto','bind','volume')) { throw 'PI_WORKSPACE_MODE must be auto, bind or volume' }
$workspaceManaged = $workspaceMode -in @('auto','volume')
if ($workspaceManaged) {
    foreach ($key in @('PI_WORKSPACE_EXCLUDE','PI_WORKSPACE_MAX_FILE_BYTES','PI_RUNTIME_BACKUP','PI_RUNTIME_BACKUP_DIR','PI_RUNTIME_BACKUP_INTERVAL_MINUTES','PI_RUNTIME_BACKUP_RETENTION','PI_RUNTIME_BACKUP_INTERVAL_SECONDS','PI_WORKSPACE_DEBOUNCE_MS','PI_WORKSPACE_VERIFY_INTERVAL_SECONDS','PI_WORKSPACE_STOP_TIMEOUT_SECONDS')) {
        $setting = Get-WorkspaceValue $key
        if ($setting) { [Environment]::SetEnvironmentVariable($key, $setting, 'Process') }
    }
}
function Invoke-WorkspaceAgent([string]$Action, [switch]$Foreground) {
    $binary = Join-Path $PSScriptRoot 'workspace-agent-windows-amd64.exe'
    $checksum = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'workspace-agent-SHA256SUMS') | Where-Object { $_ -match '^([0-9a-fA-F]{64})\s+\*?workspace-agent-windows-amd64\.exe$' } | Select-Object -Last 1
    if (-not $checksum -or (Get-FileHash -LiteralPath $binary -Algorithm SHA256).Hash -ne ($checksum -split '\s+')[0]) { throw 'Workspace helper checksum mismatch or missing checksum' }
    $repo = Get-WorkspaceValue 'PI_TARGET_REPO'
    if (-not $repo) { $repo = '..' }
    if (-not [IO.Path]::IsPathRooted($repo)) { $repo = Join-Path $PSScriptRoot $repo }
    $repo = (Resolve-Path -LiteralPath $repo).Path
    if ($Action -eq 'supervise' -and -not $Foreground) {
        # Go also acquires a per-kit OS lock, so concurrent launches are safe.
        $quotedRepo = '"' + $repo + '"'
        $quotedKit = '"' + $PSScriptRoot + '"'
        Start-Process -FilePath $binary -ArgumentList @($Action, '--repo', $quotedRepo, '--kit', $quotedKit) -WindowStyle Hidden | Out-Null
    } else {
        & $binary $Action --repo $repo --kit $PSScriptRoot
        if ($LASTEXITCODE -ne 0) { throw "Workspace helper $Action failed" }
    }
}
function Initialize-Workspace([string[]]$Commands) {
    if (-not $workspaceManaged) { return }
    if (($Commands -contains 'up') -or ($Commands -contains 'run') -or ($Commands -contains 'restart')) {
        Invoke-WorkspaceAgent prepare
        Invoke-WorkspaceAgent sync
    }
    if ($Commands -contains 'down') {
        Invoke-WorkspaceAgent stop
        if ($Commands -contains 'backup') { Invoke-WorkspaceAgent backup }
    } elseif ($Commands -contains 'stop') { Invoke-WorkspaceAgent stop }
    if (($Commands -contains 'up') -or ($Commands -contains 'restart')) { Invoke-WorkspaceAgent supervise }
}
function Assert-DeploymentContinuing {
    if ([IO.File]::Exists((Join-Path $PSScriptRoot 'accelerator/stop.requested'))) {
        throw 'deployment_stop_requested: yielding to managed shutdown'
    }
}

function Invoke-WorkspaceWaitProbe($ProbeParameters, [bool]$Retryable) {
    $result = Invoke-PinnedNativeProbe @ProbeParameters
    foreach ($delay in @(2, 5)) {
        if (-not $Retryable -or $result.exit_code -eq 0 -or
            ($result.stderr + $result.stdout) -notmatch 'timed out dialing Hyper-V socket|failed to connect to the backend') {
            break
        }
        Write-Warning "Docker backend is temporarily unavailable; retrying service startup in $delay seconds."
        Start-Sleep -Seconds $delay
        Assert-DeploymentContinuing
        $result = Invoke-PinnedNativeProbe @ProbeParameters
    }
    return $result
}

function Invoke-WorkspaceCompose {
    $compose = @($args)
    $dockerArguments = @()
    if ($workspaceManaged) {
        $context = (Invoke-WorkspaceAgent context | Out-String).Trim()
        if (-not $context) { throw 'Missing pinned Docker context' }
        $dockerArguments = @('--context', $context)
        $commands = @('up','run','restart','config','ps','logs','down','stop','start','exec','pull','build','images','top','version','ls','events','pause','unpause','kill','rm','create','cp','port','wait','watch')
        $index = 0
        while ($index -lt $compose.Count -and $compose[$index] -notin $commands) { $index++ }
        $before = @(); $after = @()
        if ($index -gt 0) { $before = @($compose[0..($index-1)]) }
        if ($index -lt $compose.Count) { $after = @($compose[$index..($compose.Count-1)]) }
        $compose = $before + @('--env-file','workspace.env','-f','compose.workspace-volume.yaml') + $after
    }
    if ((Get-WorkspaceValue 'PI_HOST_CA_MODE') -ne 'off' -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'host-trust/host-ca-bundle.pem'))) {
        $index = 0
        $commands = @('up','run','restart','config','ps','logs','down','stop','start','exec','pull','build','images','top','version','ls','events','pause','unpause','kill','rm','create','cp','port','wait','watch')
        while ($index -lt $compose.Count -and $compose[$index] -notin $commands) { $index++ }
        $before = @(); $after = @()
        if ($index -gt 0) { $before = @($compose[0..($index-1)]) }
        if ($index -lt $compose.Count) { $after = @($compose[$index..($compose.Count-1)]) }
        $compose = $before + @('-f','compose.host-trust.yaml') + $after
    }
    # PS 5.1 treats native stderr as an error under Stop; use exit status.
    $previousPreference = $ErrorActionPreference
    $previousImage = $env:PI_IMAGE
    $resolvedImage = Get-WorkspaceValue 'PI_IMAGE'
    try {
        if ($resolvedImage) { $env:PI_IMAGE = $resolvedImage }
        $ErrorActionPreference = 'Continue'
        $inspect = $compose -contains 'ps' -and $compose -contains '-q' -and $compose[-1] -eq 'production'
        $waiting = $compose -contains 'up' -and $compose -contains '--wait'
        $routeProbe = $compose -contains 'python' -and $compose -contains '-c'
        if ($waiting -or $inspect -or $routeProbe) { Assert-DeploymentContinuing }
        $command = if ($inspect -or $waiting -or $routeProbe) { Get-Command docker -ErrorAction SilentlyContinue }
        if ($command -and $command.CommandType -eq 'Application' -and
            (Get-Command Invoke-PinnedNativeProbe -ErrorAction SilentlyContinue)) {
            # Kill only the timed-out Docker client. Daemon state remains
            # unknown and is handled by the activation reconciliation code.
            $probeParams = @{Executable=$command.Source; Arguments=($dockerArguments + @('compose') + $compose);
                TimeoutMs=15000; UseCallerEnvironment=$true}
            $probeParams.CancelPath = Join-Path $PSScriptRoot 'accelerator/stop.requested'
            if ($waiting) {
                $idx = [Array]::IndexOf($compose, '--wait-timeout')
                $seconds = if ($idx -ge 0) { [int]$compose[$idx + 1] } else { 1800 }
                $probeParams.TimeoutMs = 1000 * ($seconds + 30)
            } elseif ($routeProbe) { $probeParams.TimeoutMs = 45000 }
            $retryUp = $waiting -and $compose -contains '-d' -and
                $compose -notcontains '--force-recreate' -and $compose -notcontains '--build'
            $probe = Invoke-WorkspaceWaitProbe $probeParams $retryUp
            Assert-DeploymentContinuing
            if ($waiting -and $probe.stderr) { Write-Host $probe.stderr }
            $nativeExitCode = $probe.exit_code
            if ($probe.ok -and $probe.stdout) { $probe.stdout.Trim() -split '\r?\n' }
        } else {
            & docker @dockerArguments compose @compose
            $nativeExitCode = $LASTEXITCODE
        }
    } finally {
        $ErrorActionPreference = $previousPreference
        $env:PI_IMAGE = $previousImage
    }
    $global:LASTEXITCODE = $nativeExitCode
}

function Get-DocumentPoolThreads([int]$WorkerCount = 1) {
    $value = Get-WorkspaceValue 'PI_EMBED_POOL_THREADS'
    if ($value) { $value = $value.Trim() }
    $capacity = [Environment]::ProcessorCount
    if ($value -and ($value -notmatch '^[1-9][0-9]{0,5}$' -or [int]$value -gt $capacity)) {
        throw "PI_EMBED_POOL_THREADS must be between 1 and $capacity"
    }
    $target = Get-WorkspaceValue 'PI_CPU_TARGET_PERCENT'
    if ($target) { $target = $target.Trim() } else { $target = '80' }
    if ($target -notmatch '^[1-9][0-9]{0,2}$' -or [int]$target -gt 100) {
        throw 'PI_CPU_TARGET_PERCENT must be between 1 and 100'
    }
    $limit = [Math]::Max(1, [Math]::Floor($capacity * [int]$target / (100 * $WorkerCount)))
    # Leave CPU headroom for the primary and ingestion while optional
    # document workers run alongside both.
    if (-not $value) { return [string][Math]::Max(1, [Math]::Floor($limit / 2)) }
    if ([int]$value -gt $limit) {
        Write-Warning "Document worker threads capped at $limit for $WorkerCount concurrent workers."
    }
    return [string][Math]::Min([int]$value, $limit)
}

function Get-NativePrimarySlots {
    $value = Get-WorkspaceValue 'PI_NATIVE_PARALLEL'
    if (-not $value) { return 1 }
    $value = $value.Trim()
    if ($value -notin @('1','2')) { throw 'PI_NATIVE_PARALLEL must be 1 or 2' }
    return [int]$value
}

function Set-NativeSlotArguments([string[]]$Arguments, [int]$Slots) {
    $result = @($Arguments)
    if ($Slots -eq 1) { return $result }
    $parallel = [Array]::IndexOf($result, '--parallel')
    $context = [Array]::IndexOf($result, '--ctx-size')
    if ($parallel -lt 0 -or $context -lt 0 -or
        $result[$parallel + 1] -ne '1' -or $result[$context + 1] -notmatch '^[1-9][0-9]{0,5}$') {
        throw 'Cannot safely allocate context for two native embedding slots'
    }
    $result[$parallel + 1] = '2'
    $result[$context + 1] = [string](2 * [int]$result[$context + 1])
    return $result
}

function Get-ProductionContainerIds([int[]]$RetryDelays = @()) {
    foreach ($delay in (@(0) + $RetryDelays)) {
        Assert-DeploymentContinuing
        if ($delay -gt 0) { Start-Sleep -Seconds $delay }
        try {
            $ids = @(Invoke-WorkspaceCompose --env-file deployment.env -f compose.yaml ps --status running -q production 2>$null)
            if ($LASTEXITCODE -eq 0 -and @($ids | Where-Object { $_ -notmatch '^[a-f0-9]{12,64}$' }).Count -eq 0) {
                return [pscustomobject]@{ known=$true; ids=$ids }
            }
        } catch { }
    }
    return [pscustomobject]@{ known=$false; ids=@() }
}

function Undo-FirstProductionActivation($Before, $After) {
    if (-not $Before.known -or -not $After.known -or $Before.ids.Count -ne 0) { return $false }
    if ($After.ids.Count -ne 1) { return $false }
    # The caller holds the per-kit launcher lock. Scope compensation to this
    # project's production service, leaving volumes and workers untouched.
    try {
        $current = Get-ProductionContainerIds
        if (-not $current.known -or (Compare-Object @($After.ids | Sort-Object) @($current.ids | Sort-Object))) {
            return $false
        }
        Invoke-WorkspaceCompose --env-file deployment.env -f compose.yaml stop production | Out-Host
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}
