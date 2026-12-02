param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$demoUrl = 'http://localhost:8765'
$serviceDir = Join-Path $PSScriptRoot 'coastline'
$stateDir = Join-Path $PSScriptRoot '.local/coastline-demo'

function Test-CoastlineService {
    try {
        $health = & curl.exe --noproxy '*' --silent --fail --max-time 2 'http://127.0.0.1:8765/api/health' 2>$null
        if ($LASTEXITCODE -ne 0) { return $false }
        return ($health | ConvertFrom-Json).app -eq 'coastline-demo'
    } catch { return $false }
}

if (-not (Test-CoastlineService)) {
    $runtime = Join-Path $env:LOCALAPPDATA 'Python/bin/python.exe'
    if (-not (Test-Path -LiteralPath $runtime)) {
        $runtime = (Get-Command python.exe -ErrorAction Stop).Source
    }
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    $logFile = Join-Path $stateDir 'server-error.log'
    $entryPoint = '"' + (Join-Path $serviceDir 'server.py') + '"'
    $worker = Start-Process -FilePath $runtime -ArgumentList @('-B', '-X', 'utf8', $entryPoint) -WorkingDirectory $serviceDir -WindowStyle Hidden -PassThru -RedirectStandardError $logFile
    for ($attempt = 0; $attempt -lt 24; $attempt++) {
        if (Test-CoastlineService) { break }
        if ($worker.HasExited) { break }
        Start-Sleep -Milliseconds 300
    }
    if (-not (Test-CoastlineService)) {
        throw "The Coastline demo did not start. See $logFile"
    }
}
if (-not $NoBrowser) { Start-Process $demoUrl }
Write-Output $demoUrl
