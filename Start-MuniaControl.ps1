<#
Starts the Munia Finance Control Center on http://localhost:8787.

  .\Start-MuniaControl.ps1                    Live Airwallex sandbox. Starts Docker Desktop if it is not running.
  .\Start-MuniaControl.ps1 -OfflineRehearsal  Never calls Airwallex. Reads come from the last live snapshot.
  .\Start-MuniaControl.ps1 -Fresh             Starts a new run, as Reset does: closes what the last run made in the sandbox.
  .\Start-MuniaControl.ps1 -AddOns            Also starts the Coastline and Xero add-on (8765) and the board rehearsal (8772).
  .\Start-MuniaControl.ps1 -Stop              Stops the control center. With -AddOns, stops the add-ons too.

Running it again with a different mode restarts the server in that mode.
#>
param([switch]$OfflineRehearsal, [switch]$Fresh, [switch]$AddOns, [switch]$NoBrowser, [switch]$Stop)
$ErrorActionPreference = 'Stop'
$port = 8787
$demoUrl = "http://localhost:$port"
$serviceDir = Join-Path $PSScriptRoot 'munia-control'
$stateDir = Join-Path $PSScriptRoot '.local/munia-control'
$runtime = Join-Path $env:LOCALAPPDATA 'Python/bin/python.exe'
if (-not (Test-Path -LiteralPath $runtime)) { $runtime = (Get-Command python.exe -ErrorAction Stop).Source }

function Get-LocalJson([string]$url) {
    try {
        $text = & curl.exe --noproxy '*' --silent --fail --max-time 3 $url 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return ($text -join "`n") | ConvertFrom-Json
    } catch { return $null }
}

function Get-MuniaHealth {
    $health = Get-LocalJson "http://127.0.0.1:$port/api/health"
    if ($health -and $health.app -eq 'munia-control') { return $health }
    return $null
}

function Stop-LocalServer([string]$entryPoint) {
    $needle = '*' + $entryPoint + '*'
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { $_.CommandLine -like $needle } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Start-LocalServer([string]$folder, [string[]]$arguments, [string]$logFile) {
    $entry = '"' + (Join-Path $folder $arguments[0]) + '"'
    $rest = @($arguments | Select-Object -Skip 1)
    return Start-Process -FilePath $runtime -ArgumentList (@('-B', '-X', 'utf8', $entry) + $rest) `
        -WorkingDirectory $folder -WindowStyle Hidden -PassThru -RedirectStandardError $logFile
}

function Test-Docker {
    & cmd.exe /c 'docker info >nul 2>&1'
    return $LASTEXITCODE -eq 0
}

function Start-Docker {
    if (Test-Docker) { return $true }
    $desktop = Join-Path $env:ProgramFiles 'Docker/Docker/Docker Desktop.exe'
    if (-not (Test-Path -LiteralPath $desktop)) { return $false }
    Write-Host 'Starting Docker Desktop. This can take a minute.'
    & explorer.exe $desktop
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        Start-Sleep -Seconds 3
        if (Test-Docker) { return $true }
    }
    return $false
}

$boardDir = Join-Path $PSScriptRoot 'boardroom'
$muniaEntry = Join-Path $serviceDir 'server.py'
$coastlineEntry = Join-Path (Join-Path $PSScriptRoot 'coastline') 'server.py'
$boardEntry = Join-Path $boardDir 'replay.py'

if ($Stop) {
    Stop-LocalServer $muniaEntry
    if ($AddOns) { Stop-LocalServer $coastlineEntry; Stop-LocalServer $boardEntry }
    Write-Output 'Stopped.'
    return
}

$health = Get-MuniaHealth
if ($health -and ([bool]$health.awx.offline -ne [bool]$OfflineRehearsal)) {
    Stop-LocalServer $muniaEntry
    Start-Sleep -Milliseconds 600
    $health = $null
}

if (-not $OfflineRehearsal -and -not (Start-Docker)) {
    Write-Warning 'Docker is not running, so Airwallex cannot be reached. The app opens on the last live snapshot. Start Docker Desktop, then press Read again on the Sandbox tab.'
}

if (-not $health) {
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    $logFile = Join-Path $stateDir 'server-error.log'
    $arguments = @('server.py', '--no-browser')
    if ($OfflineRehearsal) { $arguments += '--offline-rehearsal' }
    $worker = Start-LocalServer $serviceDir $arguments $logFile
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        $health = Get-MuniaHealth
        if ($health -or $worker.HasExited) { break }
        Start-Sleep -Milliseconds 300
    }
    if (-not $health) { throw "The control center did not start. See $logFile" }
}

# The first sandbox read runs in the background. Wait for it so the line below is true.
for ($attempt = 0; $attempt -lt 40 -and $health.awx.mode -eq 'live' -and -not $health.awx.last_live; $attempt++) {
    Start-Sleep -Milliseconds 500
    $health = Get-MuniaHealth
}
switch ($health.awx.mode) {
    'live' { Write-Host 'Airwallex sandbox: live.' }
    'offline' { Write-Host "Offline rehearsal: nothing is sent to Airwallex. Snapshot of $($health.awx.snapshot_at)." }
    default {
        Write-Warning "Airwallex sandbox not reachable. Showing the snapshot of $($health.awx.snapshot_at). $($health.awx.error)"
        Write-Host 'If the sandbox login has expired, run .\airwallex.ps1 auth login and approve it in the browser.'
    }
}

if ($Fresh) {
    # Not curl: Windows PowerShell strips the quotes from a native argument and can put a byte order mark before piped input.
    $client = New-Object System.Net.WebClient
    $client.Proxy = $null
    $client.Headers['Content-Type'] = 'application/json'
    try { $null = $client.UploadString("http://127.0.0.1:$port/api/action", '{"role": "presenter", "action": "reset"}') }
    catch { throw 'The run could not be reset. Press Reset in the app.' }
    Write-Host 'New run: the last one is cleared.'
}

if ($AddOns) {
    & (Join-Path $PSScriptRoot 'Start-CoastlineDemo.ps1') -NoBrowser | Out-Null
    Write-Host 'Add-on: Coastline date model with Xero draft sync on http://localhost:8765'
    if (-not (Get-LocalJson 'http://127.0.0.1:8772/state')) {
        $boardLog = Join-Path $stateDir 'boardroom-error.log'
        Start-LocalServer $boardDir @('replay.py', 'serve') $boardLog | Out-Null
    }
    Write-Host 'Add-on: board rehearsal on http://127.0.0.1:8772'
}

if (-not $NoBrowser) { Start-Process $demoUrl }
Write-Output $demoUrl
