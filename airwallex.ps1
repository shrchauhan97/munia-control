# This workspace has a dedicated sandbox login stored in a Docker volume.
$ErrorActionPreference = 'Stop'
$cliArgs = @($args)
if ($cliArgs -match '^--prod(?:=|$)') {
    throw 'The interview workspace requires the Singapore sandbox.'
}

$runArgs = @('run', '--rm', '-i', '--mount', 'type=volume,src=airwallex-interview-sandbox-home,dst=/home/node')
if (-not $MyInvocation.ExpectingInput -and -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) {
    $runArgs += '-t'
}
$login = ($cliArgs -contains 'auth') -and ($cliArgs -contains 'login') -and ($cliArgs -notcontains '--help') -and ($cliArgs -notcontains '-h')
if ($login) {
    $runArgs += @('--publish', '127.0.0.1:8421:18421', '--entrypoint', 'node')
    if (-not ($cliArgs -match '^--scope(?:=|$)')) { $cliArgs += @('--scope', 'balance:read') }
}
$runArgs += 'airwallex-interview-cli:0.5.2'
if ($login) { $runArgs += '/opt/airwallex/login-bridge.mjs' }
$runArgs += $cliArgs

if ($MyInvocation.ExpectingInput) { $input | docker @runArgs } else { docker @runArgs }
exit $LASTEXITCODE
