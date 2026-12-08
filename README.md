# Munia Finance Control Center

A deterministic finance control layer built on top of the Airwallex Singapore sandbox and official AgentOS skills for the fictional **Munia Labs** case pack.

- **Left pane:** seven findings parsed directly from the Munia finance extract and signed/unsigned order PDFs, each with clickable source citations, CEO and CFO views, and policy-gated actions.
- **Right pane:** a `#finance-ops` channel with a rule-based finance agent and a **Speaking as** role switch (CEO, CFO, CTO, Head of Marketing, Ops). Role checks execute on the server on every request; approvals, holds, and refusals write to an append-only SQLite audit log alongside the Airwallex receipt ID.
- **Top bar:** **Present** opens the 9-slide pitch deck (plus 7 drill-down slides); **Guide** starts a 26-step interactive walkthrough; **Reset** clears the current run and tidies any sandbox drafts/invoices/cards it created while keeping the full audit log.

---

## How to run

### 1. Add the Munia case pack (kept out of Git)

Create `materials/Munia_Data_Pack/` and place the six case files inside:

```text
materials/Munia_Data_Pack/
  01_Hoshino_Retail_Group_Order_Form_SIGNED.pdf
  02_Coastline_Health_Order_Form_SIGNED.pdf
  03_Orchard_Cooperative_Quote_UNSIGNED.pdf
  04_Card_Requirements_from_Munia_CFO.pdf
  Munia_Labs_Finance_Extract.xlsx
  Munia_Supplier_Payment_Schedule.xlsx
```

### 2. Install Python dependencies (Python 3.10+)

```bash
pip install openpyxl pypdf
```

### 3A. Run in offline rehearsal mode (fastest — no Docker or Airwallex login needed)

**macOS / Linux:**
```bash
python3 munia-control/server.py --offline-rehearsal
```

**Windows (PowerShell):**
```powershell
.\Start-MuniaControl.ps1 -OfflineRehearsal -Fresh
```

Opens [http://localhost:8787](http://localhost:8787). Every calculation, role check, policy hold, source citation drawer, **Present** deck, and **Guide** step works locally; actions are clearly labelled as rehearsed rather than sent to Airwallex.

### 3B. Run live against an Airwallex sandbox

**macOS / Linux (native Airwallex CLI):**
```bash
npm install -g @airwallex/cli@0.5.2
airwallex auth login
python3 munia-control/server.py
```

**Windows (Docker CLI wrapper included):**
```powershell
.\tools\Install-InterviewTools.ps1
.\airwallex.ps1 auth login
.\Start-MuniaControl.ps1 -Fresh
```

If your login spans multiple sandbox accounts, pass `AWX_ACCOUNT_ID=acct_...` in the environment; otherwise the adapter picks your authorized sandbox account automatically via `airwallex auth accounts`.

#### Windows launcher flags (`Start-MuniaControl.ps1`)

| Flag | Effect |
| --- | --- |
| *(none)* | Live Airwallex sandbox (starts Docker Desktop if stopped). |
| `-OfflineRehearsal` | Never calls Airwallex; actions are rehearsed locally. |
| `-Fresh` | Resets to a clean run and closes/deletes/voids sandbox objects from the prior run. |
| `-AddOns` | Also starts the optional Coastline (`:8765`) and Boardroom (`:8772`) add-ons. |
| `-NoBrowser` | Starts the server without opening a browser tab. |
| `-Stop` | Stops the control center (add `-AddOns` to stop add-ons too). |

---

## The seven findings

| # | Finding | What the control center enforces |
| --- | --- | --- |
| 1 | Unsigned Orchard quote (`SGD 96,000/yr`) | Kept out of billing. Any attempt to invoice is held and cites the unsigned quote. |
| 2 | Coastline go-live milestone (`AUD 190,000`) | Held until Ops posts written go-live confirmation (CEO attempt refused with HTTP 403). CFO then stages the draft invoice in Airwallex; due date follows the confirmed date. |
| 3 | Missing PO numbers (Nishikawa `JPY 6,000,000` & Hoshino) | Nishikawa stays held until a PO is on file. Hoshino Q1 stages with its signed PO and the CFO can finalise it. Includes a live usage-overage what-if slider. |
| 4 | Vietnam contractor double payment & emailed bank change (`VND 860M/mo`) | Payout requests are hard-refused for every role. The emailed bank change stays quarantined until the CFO attests out-of-band verification. Payee check reads the live Airwallex beneficiary schema without creating a payee. |
| 5 | Card limits below real spend (4 of 4 programmes) | Replays six months of historical card spend against the CFO memo limits. Cards above the USD 5,000 threshold require CFO approval before live virtual card issuance (with both monthly and per-transaction limits). |
| 6 | Budget unit mismatch (`USD 14.02M` typed vs `USD 4.10M` corrected) | Flags rows entered in thousands of VND under a USD heading with source row citations; staged invoices always inherit currency from the signed order. |
| 7 | No bank opening balance in the extract | Board cash view shows 30-day inflows vs outflows by currency without inventing a closing balance. Sandbox test balances stay isolated on the Sandbox tab. |

---

## What runs live, what is staged, and what stays with a person

| Layer | Scope |
| --- | --- |
| **Live in Airwallex sandbox** | Billing customers, products, draft invoices with line items, invoice finalisation, virtual corporate cards with limits, Vietnam beneficiary schema reads, and live Sandbox tab snapshots. Every write previews via `--dry-run`, requires an authorized role to confirm, and logs the returned Airwallex ID. |
| **Staged locally** | `#finance-ops` channel and role switch (standing in for Slack/Teams + SSO), Ops go-live confirmation, CFO out-of-band bank verification attestation, policy limit edits, and the recorded multi-lens decision brief on Finding 2. |
| **Always stays with a person** | Payouts and FX conversions are hard-refused for every role across the role table, server handler, and CLI adapter — release stays in the Airwallex Dashboard. Rate locks are explicitly reported as unavailable in AgentOS and on the Dashboard. |

No language model sits between the data pack and any displayed number: all figures are computed with Python `Decimal` arithmetic pinned to the extract date (`30 September 2026`).

---

## Code layout & tests

| Path | Role |
| --- | --- |
| `munia-control/engine.py` | Roles, permission table, hard-gate refusal copy, policy limits, and deterministic `Decimal` calculations. |
| `munia-control/datapack.py` | Parses the Excel workbooks and PDFs from `materials/Munia_Data_Pack/` with row/page citations. |
| `munia-control/control.py` | Server-side role enforcement, policy holds, dry-run preview → confirm → receipt lifecycle, and sandbox reset cleanup. |
| `munia-control/agent.py` | Rule-based intent routing and formatted channel responses. |
| `munia-control/awx.py` | Airwallex CLI adapter (native CLI or Docker container), card/bank/token redaction, and snapshot caching. |
| `munia-control/store.py` | SQLite persistence (stored under Git-ignored `.local/munia-control/`) with an append-only audit log trigger. |
| `munia-control/addons.py`, `decision_brief.json` | Recorded decision brief, Vietnam beneficiary schema check, and read-only add-on status probes. |
| `munia-control/server.py`, `munia-control/web/` | Local loopback HTTP/SSE server and zero-build vanilla JS/CSS interface (no external assets). |

Run the 39 unit tests and JS syntax check (no Docker or Airwallex login required; data-pack tests skip automatically if `materials/Munia_Data_Pack/` is absent):

```bash
cd munia-control
python3 -m pytest -q
node --check web/app.js
```

### Optional sidecar add-ons

- **Coastline milestone & Xero PKCE demo (`:8765`):** `python3 coastline/server.py` (or `.\Start-CoastlineDemo.ps1`)
- **Boardroom contractor duplicate-check replay (`:8772`):** `python3 boardroom/replay.py serve`
