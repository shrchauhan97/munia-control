$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$revision = 'ac6809a55dd0428483bb0948c47690955569f659'
$cache = Join-Path $root '.local/marketplace'
$source = Join-Path $cache "airwallex-marketplace-$revision/plugins/airwallex-agentos/skills"

if (-not (Test-Path -LiteralPath $source)) {
    $null = New-Item -ItemType Directory -Force -Path $cache
    $archive = Join-Path $cache "$revision.zip"
    Invoke-WebRequest "https://codeload.github.com/airwallex/airwallex-marketplace/zip/$revision" -OutFile $archive
    Expand-Archive -LiteralPath $archive -DestinationPath $cache -Force
}
$skills = Join-Path $root '.agents/skills'
$null = New-Item -ItemType Directory -Force -Path $skills
foreach ($skill in Get-ChildItem -LiteralPath $source -Directory) {
    if (-not (Test-Path -LiteralPath (Join-Path $skill.FullName 'SKILL.md'))) { throw "Missing skill manifest for $($skill.Name)" }
    Copy-Item -LiteralPath $skill.FullName -Destination $skills -Recurse -Force
    Write-Output "Installed $($skill.Name)"
}

$configDir = Join-Path $root '.codex'
$null = New-Item -ItemType Directory -Force -Path $configDir
$config = Join-Path $configDir 'config.toml'
$originalSettings = @'
[mcp_servers.airwallex-docs]
url = "https://mcp.sandbox.airwallex.com/docs"

[mcp_servers.airwallex-dev]
url = "https://mcp.sandbox.airwallex.com/developer"
'@
if (-not (Test-Path -LiteralPath $config)) {
    [IO.File]::WriteAllText($config, $originalSettings.TrimEnd() + [Environment]::NewLine)
} else {
    # Remove only the balance scope emitted by the previous installer for this sandbox server.
    $existing = [IO.File]::ReadAllText($config)
    $legacy = '(?m)^(\[mcp_servers\.airwallex-dev\]\r?\nurl = "https://mcp\.sandbox\.airwallex\.com/developer"\r?\n)scopes = \["r:awx_action:balances_view"\](?:\r?\n|$)'
    $updated = [regex]::Replace($existing, $legacy, '$1')
    if ($updated -cne $existing) { [IO.File]::WriteAllText($config, $updated) }
}

docker build --tag airwallex-interview-cli:0.5.2 (Join-Path $PSScriptRoot 'cli')
if ($LASTEXITCODE -ne 0) { throw 'The Airwallex Linux CLI image did not build. Check that Docker Desktop is running.' }
