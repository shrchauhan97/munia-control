# Pass only the interview connectors to this Codex process. This also supports
# MCP subcommands on installations that load those commands from user settings.
$ErrorActionPreference = 'Stop'
$settings = @(
    '-c', 'mcp_servers.airwallex-docs.url="https://mcp.sandbox.airwallex.com/docs"',
    '-c', 'mcp_servers.airwallex-dev.url="https://mcp.sandbox.airwallex.com/developer"',
    '-c', 'mcp_servers.airwallex-dev.scopes=["r:awx_action:balances_view"]'
)
Push-Location -LiteralPath $PSScriptRoot
try {
    codex @settings @args
    $cliExit = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $cliExit
