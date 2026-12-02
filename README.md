# Airwallex interview workspace

Open [the interview notes](materials/Interview%20notes.md) for the appointment, what the panel expects, and a guide to the case files. Both original email attachments and the six extracted files are in `materials/`.

## Run the tools from PowerShell

Open a terminal in this folder with Docker Desktop running. The Windows launcher runs the official Linux CLI in a local container. Its sandbox login persists in the Docker volume `airwallex-interview-sandbox-home`. The container receives no mounted case files. Pipe selected input to the CLI when a workflow needs it.

```powershell
.\airwallex.ps1 --version
.\airwallex.ps1 auth whoami
.\airwallex.ps1 --dry-run balances get-current
```

To start terminal Codex here with the sandbox Developer MCP and Docs MCP available, run `./codex-airwallex.ps1`. The same launcher supports `mcp get airwallex-docs` and `mcp get airwallex-dev`. It passes those two endpoints to this invocation. The installer also prepares project settings for Codex Desktop when this folder is opened as a trusted project.

## Sign in and verify the sandbox

1. Register a sandbox account with **Singapore** as the business country. [Sandbox sign-up](https://www.sandbox.airwallex.com/signup/sandbox)
2. Run the first command below and complete consent in your browser. The CLI waits up to five minutes. Keep the terminal open until the browser returns to the laptop. The first check needs the `balance:read` scope. Authorize any additional sandbox scopes when the corresponding demo workflow has been chosen.
3. Run `auth whoami` and check for `mode: sandbox` and `is_authenticated: true`. Run `balances get-current` to read the provider’s response. An empty wallet is a valid result. A dry run only previews the request.
4. Authorize the separate Developer MCP login with the last command. From this folder’s Codex session, ask the Developer MCP to list an existing sandbox resource and verify its response. Public docs search works before login.

```powershell
.\airwallex.ps1 auth login --scope balance:read
.\airwallex.ps1 auth whoami
.\airwallex.ps1 balances get-current
.\codex-airwallex.ps1 mcp login airwallex-dev
```

## Installed and checked on 3 December 2026

| Component | Observed result |
| --- | --- |
| Airwallex CLI | Version `0.5.2` runs through PowerShell. A balance preview selected the sandbox host. The Windows browser reached the Linux callback listener on `127.0.0.1:8421`. |
| Docs MCP | Initialized with Airwallex, listed two tools and successfully searched the public docs for the balance endpoint. |
| Developer MCP | The scoped Codex launcher resolved the provider URL. The endpoint returned its OAuth challenge before account authorization. |
| AgentOS | Six official skills installed under `.agents/skills` from revision `ac6809a55dd0428483bb0948c47690955569f659` of the [Airwallex marketplace](https://github.com/airwallex/airwallex-marketplace/tree/ac6809a55dd0428483bb0948c47690955569f659/plugins/airwallex-agentos/skills). |

The skills cover contract-to-billing, cashflow, card provisioning, beneficiary creation, agentic card purchases and general best practices. Use them with the sandbox CLI. Airwallex documents its hosted AgentOS MCP as a production connector. The interview workspace uses the sandbox Developer MCP. [AgentOS](https://www.airwallex.com/docs/developer-tools/ai/agentos.md) · [Developer connectors](https://www.airwallex.com/docs/developer-tools/ai/developer-connector.md) · [CLI](https://www.airwallex.com/docs/developer-tools/cli.md)

To rebuild the pinned image and reinstall the official project skills, run `./tools/Install-InterviewTools.ps1`. Original materials and local account state are excluded from Git.
