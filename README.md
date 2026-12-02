# Airwallex interview workspace

Open [the interview notes](materials/Interview%20notes.md) for the appointment, what the panel expects, and a guide to the case files. Both original email attachments and the six extracted files are in `materials/`.

The Singapore account **Sandbox Business** is active. The project CLI and Developer MCP are signed in with permission to view balances. Both returned the same 46 cash-currency balances on 3 December.

## Run the tools from PowerShell

Open a terminal in this folder with Docker Desktop running. The Windows launcher runs the official Linux CLI in a local container. Its sandbox login persists in the Docker volume `airwallex-interview-sandbox-home`. The container receives no mounted case files. Pipe selected input to the CLI when a workflow needs it.

```powershell
.\airwallex.ps1 --version
.\airwallex.ps1 auth whoami
.\airwallex.ps1 balances get-current
```

To start terminal Codex here with the sandbox Developer MCP and Docs MCP available, run `./codex-airwallex.ps1`. The same launcher supports `mcp get airwallex-docs` and `mcp get airwallex-dev`. It passes those two endpoints to this invocation. The installer also prepares project settings for Codex Desktop when this folder is opened as a trusted project.

## Recheck before the interview

1. Run `./airwallex.ps1 auth whoami` and check for `mode: sandbox` and `is_authenticated: true`. Run `./airwallex.ps1 balances get-current` to read the provider’s current values.
2. Start `./codex-airwallex.ps1` and ask it to call the Airwallex Developer MCP tool `get_account_balances` with `account_type` set to `cash`. Check the five currencies below against the CLI output from the same session.
3. If either login expires, renew that connection using its command below. Keep the terminal open while completing Airwallex consent in the browser. The CLI callback on this laptop uses `127.0.0.1:8421` and expires after five minutes.

```powershell
.\airwallex.ps1 auth login --scope balance:read
.\codex-airwallex.ps1 mcp login airwallex-dev --scopes r:awx_action:balances_view
```

At verification, the available test balances were SGD 10,000,000 and USD 10,000,000. AUD, JPY and VND were zero. These are the sandbox opening figures. Use the supplied finance extract for Munia’s historical cash position.

## Installed and checked on 3 December 2026

| Component | Observed result |
| --- | --- |
| Airwallex CLI | Version `0.5.2` retained sandbox authentication in a fresh Linux container and `balances get-current` returned 46 cash currencies. The image includes Debian’s CA certificates for TLS verification. |
| Docs MCP | Initialized with Airwallex, listed two tools and successfully searched the public docs for the balance endpoint. |
| Developer MCP | A fresh Codex session reported OAuth authentication. Its `get_account_balances` response matched the CLI on available, pending, reserved and total amounts for all 46 currencies. The approved scope exposes two balance tools and two documentation tools. |
| AgentOS | Six official skills installed under `.agents/skills` from revision `ac6809a55dd0428483bb0948c47690955569f659` of the [Airwallex marketplace](https://github.com/airwallex/airwallex-marketplace/tree/ac6809a55dd0428483bb0948c47690955569f659/plugins/airwallex-agentos/skills). |

The skills cover contract-to-billing, cashflow, card provisioning, beneficiary creation, agentic card purchases and general best practices. Use them with the sandbox CLI. Airwallex documents its hosted AgentOS MCP as a production connector. The interview workspace uses the sandbox Developer MCP. [AgentOS](https://www.airwallex.com/docs/developer-tools/ai/agentos.md) · [Developer connectors](https://www.airwallex.com/docs/developer-tools/ai/developer-connector.md) · [CLI](https://www.airwallex.com/docs/developer-tools/cli.md)

To rebuild the pinned image and reinstall the official project skills, run `./tools/Install-InterviewTools.ps1`. Original materials and local account state are excluded from Git.
