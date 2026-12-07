# Airwallex interview workspace

## Munia finance control center

Run `.\Start-MuniaControl.ps1` in this folder to open the [control center](http://localhost:8787). This is the main demo. The board rehearsal and the Coastline demo further down are add-ons to it.

The left side shows seven findings from the fictional Munia data pack. Each has its source, what it means for the CEO and the control the CFO gets. The right side is a `#finance-ops` channel with a finance agent in it. **Speaking as** changes who is asking: CEO, CFO, CTO, Head of Marketing or Ops. The server checks that role on every request, so a refusal comes from the server and is written to the audit log.

| Launcher option | Effect |
| --- | --- |
| none | Live Airwallex sandbox. Starts Docker Desktop when it is not running. |
| `-OfflineRehearsal` | Never calls Airwallex. Reads come from the last live snapshot and every action is labelled as rehearsed. |
| `-AddOns` | Also starts the Coastline demo on port 8765 and the board rehearsal on port 8772. |
| `-NoBrowser` | Starts the server without opening a tab. |
| `-Stop` | Stops the control center. With `-AddOns`, stops the add-ons too. |

Running the launcher again with the other mode restarts the server in that mode. If the sandbox cannot be reached, the app opens on the last live snapshot and says so in the top bar. Start Docker Desktop and press **Read again** on the Sandbox tab. If the sandbox login has expired, run `.\airwallex.ps1 auth login`. The launcher needs the Windows Python with openpyxl and pypdf, the CLI image from `tools/Install-InterviewTools.ps1`, and the private case files in `materials/`.

### The seven findings

| # | Finding | What the app does with it |
| --- | --- | --- |
| 1 | An unsigned Orchard quote that reads like revenue | Kept out of billing. An attempt to invoice it is held and the rule is cited. |
| 2 | AUD 190,000 from Coastline that cannot be invoiced yet | Held until Ops posts the written go-live confirmation. The CEO's attempt to confirm it is refused. The CFO then stages the draft invoice in the sandbox, and the due date follows the confirmed date. |
| 3 | Missing PO numbers at Nishikawa and Hoshino | Nishikawa stays held until its PO is on file. Hoshino's first quarter is staged with its PO and the CFO can finalise it. A what-if prices usage above the included volume. |
| 4 | A double payment and an emailed bank change in Vietnam | A payout request is refused for every role. The changed account stays quarantined until the CFO records a check made outside email. A payee check reads the Airwallex beneficiary schema and creates nothing. |
| 5 | Card limits that would decline cloud and advertising spend | Six months of card spend are replayed against the memo's limits. A card above the approval threshold needs the CFO, and is then issued in the sandbox with a monthly and a per-transaction limit. |
| 6 | A budget tab that mixes units, and an invoice in the wrong currency | Flagged with the source rows, the total as typed and the total with units corrected. A staged invoice takes its currency from the signed order. |
| 7 | No bank balance in the data | The board view shows money in and out by currency and states no balance. Sandbox test funds are shown apart on the Sandbox tab. |

### What runs, what is staged and what a person does

| Kind | Scope |
| --- | --- |
| Runs in the Airwallex sandbox | Billing customers, products, draft invoices with line items, finalising an invoice, virtual cards with limits, beneficiary schema reads, and the balances and records on the Sandbox tab. Each action is previewed with a CLI dry run of its main request, then confirmed by a role that is allowed to, and logged with the ID Airwallex returned. An invoice is read back after it is created. |
| Staged in this app | The channel and its role switch stand in for a chat workspace and single sign-on. The go-live confirmation, the bank-detail check and policy limit changes are inputs recorded here. The decision brief on trap 2 is a recording made once. Its amounts and dates are computed when it is opened, and it lifts no hold. |
| Left to a person | Payouts and currency conversion are refused for every role and are done in the Airwallex Dashboard. A rate lock is not available through AgentOS or on the Dashboard. Finalising an invoice is the CFO's decision. |

The agent in the channel is rule-based. A message is matched to an intent, the figure is computed in code from the data pack with a row or page citation, and no model sits between the data and a number. Figures are pinned to the extract date of 30 September 2026.

### Guide, slides and reset

**Guide** starts a 26-step walkthrough. It points at the next control and moves on when the step is done. The order is reset, trap 2, trap 5, trap 4, trap 3, trap 1, trap 6, the board view for trap 7, the audit log, the sandbox and a closing slide. The steps for trap 6, the board view, the audit log and the sandbox have nothing to click and wait for **Next**. **Present** opens the deck: nine slides for the pitch, then one detail slide for each finding, all built from the same data. A link can open a given view: `#tab=board`, `#role=cfo`, `#open=T2,T5`, `#mode=lane`, `#present=3` or `#guide=1`.

**Reset** starts a new run. It clears the run's messages, staged inputs, limit changes and receipts. In the sandbox it closes the cards the run issued, deletes its draft invoices and voids its finalised ones. The audit log keeps every row.

The Sandbox tab lists the two add-ons with their status and a link. It reads their status and sends them nothing. A question about the ledger in the channel is answered from that status.

### Where the rules live

| File in `munia-control/` | Holds |
| --- | --- |
| `engine.py` | Roles, the permission table, the fixed refusal wording for payouts, conversion and rate locks, default policy limits, and every figure. It never reads the clock. |
| `datapack.py` | Reads the finance extract and the PDFs in `materials/`. |
| `control.py` | Role checks, holds, the preview, confirm and receipt flow for each action, reset and clean-up. |
| `agent.py` | Matches a channel message to an intent and builds the reply from engine figures. |
| `awx.py` | Runs the Airwallex CLI container, withholds card and bank identifiers before a result is stored or shown, and keeps the last live snapshot. |
| `store.py` | SQLite state. The audit table rejects updates and deletes. |
| `addons.py`, `decision_brief.json` | The decision brief, the payee check and the add-on status reads. |
| `server.py`, `web/` | A loopback server and the interface, with no build step and no external assets. |

Run state is saved under Git-ignored `.local/munia-control` as a SQLite file and the last live snapshot. To run the 39 checks:

```powershell
cd munia-control
& "$env:LOCALAPPDATA/Python/bin/python.exe" -m pytest -q
node --check web/app.js
```

The engine checks read the private data pack and are skipped without it. No check calls Docker or Airwallex.

### Sandbox checks on 7 December 2026

| Capability | Observed in Sandbox Business |
| --- | --- |
| Card limits | A virtual card created with a monthly limit alone came back with a per-transaction limit of 10,000 as well. The control center sends both limits, and the create response returned both. |
| Invoice clean-up | `invoices delete` removed a draft. On a finalised invoice it returned “The Invoice status ISSUED is invalid for operation delete”, and `invoices void` worked. |
| Reset | After one reset, a fresh read returned the run's card as `CLOSED` and its finalised invoice as `VOIDED`. The deleted draft could no longer be read. |
| Beneficiary schema | `beneficiary-schemas generate` returned the required fields for a company and an individual payee in Vietnam. Nothing was created. |

## Live board rehearsal

Open the [projector](http://127.0.0.1:8772/) and give the panel the 30 July contractor decision. To start the projector from the Airwallex folder, run the command below and keep that terminal open. It uses the private finance extract and the installed Python with openpyxl.

```powershell
& "$env:LOCALAPPDATA/Python/bin/python.exe" -B .\boardroom\replay.py serve
```

The opening recreates a payment request from a recorded payment. The panel can inspect earlier payments before voting. The next scene reveals the original outcome and the August correction. The replay tests a lookback against earlier recorded payments for the same contractor, currency and amount. Each of the 30 positive contractor payments is evaluated independently. An entry flagged for review needs its underlying invoice checked. The bank history supplies no counterfactual savings figure.

For an unscripted question, keep this project open in a second, signed-in Codex window. Dictate the panel's question to that session. Ask it to read the actual contractor rows, calculate the answer and project it. The projector listens on loopback and updates when the presenter or the agent uses the controls below. The browser works with the on-screen controls on its own. The agent operates through the second session.

| Controller command after `replay.py` | Effect on the projector |
| --- | --- |
| `inspect` | Read the current result and source row numbers. |
| `rule 30` | Project the result for any lookback from 1 to 60 calendar days. |
| `find` | Search those windows and show the shortest one that flags just the documented July duplicate on this sample. |
| `publish --question "…" --answer "…" --rows 25 29 32` | Project a new answer written in the room alongside the cited contractor rows from the original workbook. The app checks that the cited rows exist and displays them verbatim. The presenter reviews the interpretation. |
| `board` | Draft the board note from the rule currently on screen. |
| `wallet` | On the board note, compare the staged October run with a fresh VND balance read from the Airwallex sandbox. Start Docker and the existing balance service with `.\Start-CoastlineDemo.ps1 -NoBrowser` to use this step. |
| `reset` | Return to the opening payment request. |

The board note applies the panel's rule to a hypothetical 28 October run using September's five amounts. The balance button reads the real sandbox on the day of the rehearsal. The forecast and the sandbox have different dates and accounts. Operator and agent commands change only this rehearsal.

## Coastline live demo

Run `.\Start-CoastlineDemo.ps1` in this folder to open the [local demo](http://localhost:8765). The launcher uses Python with pypdf and the signed order in the private materials folder. The existing Windows Python installation includes pypdf. The server listens on loopback and saves rehearsal state under Git-ignored `.local/coastline-demo`.

Select **Target date** for a staged 30 November 2026 confirmation, then **3-week delay** for 21 December. The date picker accepts the panel’s own date. Both cards use the same revision. The AUD 190,000 milestone is due on 14 December or 4 January respectively, assuming same-day issue and payment on terms. **Signed order** opens the exact source. The separate signing instalment and GST are excluded from the displayed subtotal.

**Connections → Connect a Demo Company** links the local app to Xero. Register a desktop PKCE app in [Xero developer apps](https://developer.xero.com/app/manage), set its redirect URI to `http://localhost:8765/xero/callback`, then enter its public client ID in Connections. Select a Xero Demo Company during consent. An Australian demo has AUD as its base currency. The app checks Xero’s organisation flag and AUD availability before every invoice write. Select **Sync current draft** after connecting. Each date change then updates the same draft, reads it back from Xero, and publishes the forecast only when the dates and line items match. A failed read-back keeps the prior revision visible and offers a retry. Before connecting, the invoice is labelled **Local preview**. [Xero desktop authorization](https://developer.xero.com/documentation/guides/oauth2/pkce-flow/) · [Xero draft invoices](https://developer.xero.com/documentation/api/accounting/invoices)

The provider grants are invoice and contact management, organisation settings read, and offline access. The app uses them for the fictional Coastline contact and one unissued sales draft. Windows encrypts the saved OAuth session for the current OS user. **Connections → Read sandbox balances** calls the existing Airwallex sandbox CLI and timestamps the result. These seeded balances are independent of the CEO forecast.

For the technical walkthrough, the reviewed contract-to-billing extraction maps page-one terms to two line items. The browser sends a staged written confirmation to a local event endpoint. Python calculates dates using calendar days, SQLite records each revision, and Xero supplies a distinct provider receipt when connected. The presentation runs locally and requires no external frontend assets.

Open [the interview notes](materials/Interview%20notes.md) for the appointment, what the panel expects, and a guide to the case files. Both original email attachments and the six extracted files are in `materials/`.

The interview uses the Singapore account **Sandbox Business**. The CLI and Developer MCP use separate OAuth grants. Each reported the same 46 cash-currency balances on 3 December using the original balance-view grants.

## Run the tools from PowerShell

Open a terminal in this folder with Docker Desktop running. The Windows launcher runs the official Linux CLI in a local container. Its sandbox login persists in the Docker volume `airwallex-interview-sandbox-home`. The container receives no mounted case files. For account-level commands the launcher selects **Sandbox Business** when it is the sole authorized account. If several accounts are authorized, use `auth accounts` and pass `--account-id` explicitly. Pipe selected input to the CLI when a workflow needs it.

```powershell
.\airwallex.ps1 --version
.\airwallex.ps1 auth whoami
.\airwallex.ps1 balances get-current
```

To start terminal Codex here with the sandbox Developer MCP and Docs MCP available, run `./codex-airwallex.ps1`. The same launcher supports `mcp get airwallex-docs` and `mcp get airwallex-dev`. It passes those two endpoints to this invocation. The installer also prepares project settings for Codex Desktop when this folder is opened as a trusted project.

## Recheck before the interview

1. Run `./airwallex.ps1 auth whoami` and check for `mode: sandbox` and `is_authenticated: true`. Run `./airwallex.ps1 balances get-current` to read the provider’s current values.
2. Run `./airwallex.ps1 auth accounts` to identify **Sandbox Business**. Start `./codex-airwallex.ps1` and call the Developer MCP tool `get_account_balances` with that `account_id` and `account_type` set to `cash`. Compare its results with the CLI in the same session.
3. To renew a grant, run the corresponding command below. Keep the terminal open and select **Sandbox Business** during Airwallex consent. The CLI requests its native permissions unless you pass `--scope`. The MCP example repeats the 11 permissions tested on 6 December. You can change the list for another workflow. Re-running the installer migrates its old balance-only project setting. The CLI callback on this laptop uses `127.0.0.1:8421` and expires after five minutes.

```powershell
.\airwallex.ps1 auth login

$sandboxScopes = @(
    'r:awx_action:balances_view', 'r:awx_action:global_accounts_view', 'r:awx_action:conversions_view',
    'r:awx_action:contact_management_view', 'w:awx_action:contact_management_edit',
    'r:awx_action:issuing_cards_view', 'w:awx_action:issuing_cards_edit', 'r:awx_action:issuing_cardholders_view',
    'r:org_action:billing.customer_view', 'r:org_action:billing.invoice_view', 'w:org_action:billing.invoice_edit'
) -join ','
.\codex-airwallex.ps1 mcp login airwallex-dev --scopes $sandboxScopes
```

At verification, the available test balances were SGD 10,000,000 and USD 10,000,000. AUD, JPY and VND were zero. These are the sandbox opening figures. Use the supplied finance extract for Munia’s historical cash position.

## Sandbox checks on 6 December 2026

Airwallex confirmed the sandbox email and both OAuth connections. The native CLI requested 33 permissions. The Developer MCP exposed 35 tools with the 11 scopes above.

| Capability | Observed in Sandbox Business |
| --- | --- |
| Accounts and FX | The CLI returned 46 currency balances, one global account, nine beneficiaries and an indicative USD/SGD rate. The MCP also read balances, payees, cards, global accounts, invoices and FX. |
| Billing | The CLI created a test customer and an unsent AUD invoice. An independent read returned the same invoice and customer, with status `DRAFT`. |
| Cards | The CLI issued a single-use virtual commercial card to a test delegate. A fresh read confirmed the SGD 1 lifetime cap and `INACTIVE` status after suspension. |
| Beneficiary validation | The CLI accepted a complete existing UK sandbox payee. Removing the account identifiers from the same request returned HTTP 400 `validation_failed`. Fetching the local VND beneficiary schema also succeeded. |
| Account and name verification | Airwallex’s published UK example returned HTTP 401 on both the CLI and Developer MCP. Neither returned a bank or name-match result. |

## Installed and checked on 3 December 2026

| Component | Observed result |
| --- | --- |
| Airwallex CLI | Version `0.5.2` retained sandbox authentication in a fresh Linux container and `balances get-current` returned 46 cash currencies. The image includes Debian’s CA certificates for TLS verification. |
| Docs MCP | Initialized with Airwallex, listed two tools and successfully searched the public docs for the balance endpoint. |
| Developer MCP | A fresh Codex session reported OAuth authentication. Its `get_account_balances` response matched the CLI on available, pending, reserved and total amounts for all 46 currencies. The approved scope exposes two balance tools and two documentation tools. |
| AgentOS | Six official skills installed under `.agents/skills` from revision `ac6809a55dd0428483bb0948c47690955569f659` of the [Airwallex marketplace](https://github.com/airwallex/airwallex-marketplace/tree/ac6809a55dd0428483bb0948c47690955569f659/plugins/airwallex-agentos/skills). |

The skills cover contract-to-billing, cashflow, card provisioning, beneficiary creation, agentic card purchases and general best practices. Use them with the sandbox CLI. Airwallex documents its hosted AgentOS MCP as a production connector. The interview workspace uses the sandbox Developer MCP. [AgentOS](https://www.airwallex.com/docs/developer-tools/ai/agentos.md) · [Developer connectors](https://www.airwallex.com/docs/developer-tools/ai/developer-connector.md) · [CLI](https://www.airwallex.com/docs/developer-tools/cli.md)

To rebuild the pinned image and reinstall the official project skills, run `./tools/Install-InterviewTools.ps1`. Original materials and local account state are excluded from Git.
