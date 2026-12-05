# This workspace has a dedicated sandbox login stored in a Docker volume.
$ErrorActionPreference = 'Stop'
$cliArgs = @($args)
if ($cliArgs -match '^--prod(?:=|$)') {
    throw 'The interview workspace requires the Singapore sandbox.'
}

$image = 'airwallex-interview-cli:0.5.2'
$homeMount = 'type=volume,src=airwallex-interview-sandbox-home,dst=/home/node'
$runArgs = @('run', '--rm', '-i', '--mount', $homeMount)
if (-not $MyInvocation.ExpectingInput -and -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) {
    $runArgs += '-t'
}
$login = ($cliArgs -contains 'auth') -and ($cliArgs -contains 'login') -and ($cliArgs -notcontains '--help') -and ($cliArgs -notcontains '-h')
if ($login) {
    $runArgs += @('--publish', '127.0.0.1:8421:18421', '--entrypoint', 'node')
}
# An organisation grant requires an account for some commands. Let the CLI say which ones.
$skipLookup = $cliArgs -match '^(auth|completion|feedback|--help|-h|--tree|--version|-V|--api-schema-only|--dry-run|--account-id(?:=.*)?)$'
if ($cliArgs.Count -and -not $skipLookup) {
    $usage = docker run --rm --network none $image @cliArgs --help 2>$null
    if ($LASTEXITCODE -eq 0 -and $usage -match '^\s+--account-id\s') {
        $accountJson = docker run --rm --mount $homeMount $image --compact auth accounts 2>$null
        if ($LASTEXITCODE -eq 0) {
            $accounts = @(($accountJson -join "`n" | ConvertFrom-Json).items)
            if ($accounts.Count -eq 1 -and $accounts[0].name -ceq 'Sandbox Business' -and $accounts[0].account_id) {
                $cliArgs += @('--account-id', $accounts[0].account_id)
            }
        }
    }
}
$runArgs += $image
if ($login) { $runArgs += '/opt/airwallex/login-bridge.mjs' }
$runArgs += $cliArgs

if ($MyInvocation.ExpectingInput) { $input | docker @runArgs } else { docker @runArgs }
exit $LASTEXITCODE
