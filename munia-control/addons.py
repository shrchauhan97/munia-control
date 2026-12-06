"""Add-ons around the core control center. Each one is optional and says so when absent."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import json
from pathlib import Path
import urllib.request

import engine
from control import Refusal, call_summary
from engine import dmy, money

BRIEF = Path(__file__).resolve().parent / "decision_brief.json"
BACKS = {"hold": "Keep it out", "count": "Count it now"}
WORDS = ["None", "One", "Two", "Three", "Four", "All five"]
# Schema fields the data pack already answers, and plain names for the ones it does not.
ON_FILE = {"entity_type", "bank_country_code", "account_currency", "transfer_method", "type", "company_name", "country_code"}
DETAIL_WORDS = {"swift_code": "SWIFT code", "state": "province"}


def decision_brief(control, role, item=None, params=None, confirm=False):
    """A recorded second opinion on one question: should December count Coastline?

    The lenses and their reasons were recorded ahead of time and hold no figures. Every amount
    and date here is computed now by the engine. The brief advises: it lifts no hold.
    """
    control.guard(role, "ask", "the decision brief")
    recorded = json.loads(BRIEF.read_text(encoding="utf-8"))
    lenses = recorded["lenses"]
    view = engine.coastline_view(control.pack, control.sim)
    december = engine.forward_view(control.pack, control.policy, control.sim)["december_aud"] or {}
    amount = money("AUD", view["milestone"])
    hold = [lens["name"] for lens in lenses if lens["backs"] == "hold"]
    count = [lens["name"] for lens in lenses if lens["backs"] == "count"]
    tally = (f"{WORDS[len(hold)]} keep it out until go-live is confirmed in writing."
             + (f" {WORDS[len(count)]} would count it now." if count else ""))
    if view["confirmed"]:
        done = view["confirmed"]
        inside = done["month"] == view["december"]
        settles = {"tone": "pos" if inside else "warn", "label": "Settled since this was recorded",
                   "text": (f"Go-live was confirmed in writing on {dmy(done['confirmed'])}. The invoice is due {dmy(done['due'])}, "
                            + ("inside December." if inside else "outside December."))}
    else:
        settles = {"tone": "warn", "label": "What settles it",
                   "text": (f"Written go-live confirmation, posted by {dmy(view['latest_for_december'])}. On the "
                            f"{dmy(view['target']['confirmed'])} target the invoice is due {dmy(view['target']['due'])}. "
                            f"A three-week slip moves it to {dmy(view['slip']['due'])}, and December then carries "
                            f"{money('AUD', december.get('firm', 0))} of Australian dollar receipts instead of "
                            f"{money('AUD', december.get('firm', 0) + view['milestone'])}.")}
    when = dmy(date.fromisoformat(recorded["recorded"]))
    subject = "Decision brief: Coastline in December"
    audit_id = control.store.audit(role, "decision_brief", "RECORDED", subject=subject,
                                   rule_cited="A decision brief advises. It approves nothing and lifts no hold.",
                                   source_citation=view["cite"]["label"],
                                   detail=f"Recorded council run of {when} shown. {len(hold)} keep it out, {len(count)} count it.")
    rows = [{"label": "Keep it out of December", "value": f"{len(hold)} of {len(lenses)} lenses", "note": ", ".join(hold)}]
    if count:
        rows.append({"label": "Count it now", "value": f"{len(count)} of {len(lenses)} lenses", "note": ", ".join(count)})
    if view["confirmed"]:
        rows.append({"label": "Go-live confirmed", "value": dmy(view["confirmed"]["confirmed"]), "note": "in writing, since this was recorded"})
    else:
        rows.append({"label": "Confirmation needed by", "value": dmy(view["latest_for_december"]), "note": "in writing, posted by Ops"})
    if not control.staged.get("coastline_deposit"):
        rows.append({"label": "Billable today", "value": money("AUD", view["deposit"]), "note": "signing instalment, ready to stage"})
    control.say("agent", (f"{control_handle(role)} asked for a second opinion on counting Coastline's {amount} in December. {tally} "
                          "It is advice only. The hold stays until Ops posts the confirmation."),
                [{"type": "facts", "title": subject, "rows": rows, "cite": view["cite"], "state": "Recorded run", "tone": "offline",
                  "note": f"Five model lenses, recorded {when}. No model runs in this room."}],
                trace={"intent": "decision_brief", "sources": [view["cite"]["label"], f"Council run recorded {when}"], "calls": 0})
    return {"ok": True, "audit_id": audit_id, "result": {
        "title": subject, "cite": view["cite"],
        "text": f"Should the December forecast count Coastline's {amount}? Five lenses argued it from the same contract terms. {tally}",
        "columns": ["Lens", "Position", "Strongest reason"],
        "rows": [[lens["name"], BACKS[lens["backs"]], lens["why"]] for lens in lenses],
        "strip": settles,
        "note": (f"Recorded council run, {when}: five model lenses, each given only the order form's terms and dates. No model is "
                 "called while this runs, and no probability is shown because the data holds none. The brief advises. "
                 "It approves nothing and lifts no hold.")}}


def payee_check(control, role):
    """What Airwallex needs before each Vietnam payee can be saved, read from its own schema.

    The data pack holds each payee's name, country and currency and none of the bank details.
    Nothing is created: this build never saves a payee and never sends a payout.
    """
    schedule = [row for row in control.pack.schedule["rows"] if row["currency"] == "VND"]
    calls, needed = [], {}
    for kind in ("COMPANY", "PERSONAL"):
        result = control.awx.call(("beneficiary-schemas", "generate"), account=True, flags={
            "--bank-country-code": "VN", "--account-currency": "VND", "--transfer-method": "LOCAL", "--entity-type": kind})
        calls.append(result)
        if not result["ok"]:
            raise Refusal(502, "RECORDED", f"Airwallex did not return the payee schema. {result.get('error') or ''}".strip())
        needed[kind] = [DETAIL_WORDS.get(field["key"], field["key"].replace("_", " "))
                        for field in result["data"]["fields"] if field.get("required") and field["key"] not in ON_FILE]
    rows = []
    for row in schedule:
        kind = "PERSONAL" if "individual" in row["payee"].lower() else "COMPANY"
        rows.append({"payee": row["payee"], "kind": "Individuals" if kind == "PERSONAL" else "Company",
                     "details": needed[kind], "cite": row["cite"]})
    changes = [change for change in engine.supplier_controls(control.pack, control.sim)["bank_changes"] if not change["verified"]]
    cached = any(call["mode"] == "cached" for call in calls)
    source = "Airwallex sandbox, beneficiary-schemas generate"
    subject = "Vietnam payee details"
    audit_id = control.store.audit(role, "validate_beneficiaries", "RECORDED", subject=subject,
                                   rule_cited="A payee is saved only from details verified outside email.", source_citation=source,
                                   detail=f"Schema read for {len(rows)} schedule rows. Nothing was created.")
    control.say("agent", (f"{control_handle(role)} asked what Airwallex needs before the Vietnam payees can be saved. "
                          "None of the bank details are in the data pack, so nothing is saved and nothing can be paid yet."),
                [{"type": "facts", "title": "Payee details still to collect", "cite": schedule[0]["cite"] if schedule else None,
                  "rows": [{"label": row["payee"], "value": f"{len(row['details'])} details", "note": ", ".join(row["details"])}
                           for row in rows],
                  "state": "Nothing created", "tone": "offline", "call": call_summary(calls[-1])}],
                trace={"intent": "validate_beneficiaries", "sources": [source], "calls": len(calls)})
    result = {
        "title": "What Airwallex needs for each Vietnam payee", "cite": schedule[0]["cite"] if schedule else None,
        "text": ("Before a payee can be saved for a dong payout, Airwallex asks for the details below. The data pack holds each "
                 "payee's name, country and currency, and none of the bank details."),
        "columns": ["Payee", "Saved as", "Still to collect"],
        "rows": [[row["payee"], row["kind"], sentence(", ".join(row["details"]))] for row in rows],
        "note": (("Read from the last live snapshot of the sandbox schema." if cached else "Read live from the Airwallex sandbox schema.")
                 + " Nothing was created. This build never saves a payee and never sends a payout.")}
    if changes:
        result["strip"] = {"tone": "warn", "label": changes[0]["payee"],
                           "text": "New bank details arrived by email. They are not used until the CFO records a call-back on a number already on file."}
    return {"ok": True, "audit_id": audit_id, "result": result}


LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def local_json(url):
    """Read one of the side apps on this machine. None when it is not running."""
    try:
        with LOCAL.open(url, timeout=0.4) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def side_apps(_control=None):
    """The two earlier builds, when they run beside this one. Their status is read and nothing is sent to them."""
    with ThreadPoolExecutor(2) as pool:  # both at once: a stopped add-on then costs one short wait, not two
        coastline, board = pool.map(local_json, ("http://127.0.0.1:8765/api/state", "http://127.0.0.1:8772/state"))
    if coastline is not None and not isinstance(coastline.get("xero"), dict):
        coastline = None
    lines = []
    if coastline:
        xero, draft = coastline["xero"], coastline.get("receipt") or {}
        lines.append(f"Xero is connected to {xero['org']}." if xero.get("connected") and xero.get("org")
                     else "Xero is not connected, so the invoice there is a local preview.")
        try:
            lines.append(f"Last draft read back from Xero on {dmy(datetime.fromisoformat(draft['checkedAt']).astimezone().date())}: "
                         f"{draft['number']}, go-live {dmy(date.fromisoformat(draft['date']))}, "
                         f"due {dmy(date.fromisoformat(draft['due']))}.")
        except (KeyError, TypeError, ValueError):
            pass
    return [
        {"key": "coastline", "name": "Coastline date model with Xero draft sync", "url": "http://localhost:8765",
         "running": coastline is not None, "lines": lines,
         "what": "Move the go-live date and one draft invoice is updated in a Xero demo company, then read back."},
        {"key": "boardroom", "name": "Board rehearsal of the July double payment", "url": "http://127.0.0.1:8772",
         "running": board is not None and "phase" in board, "lines": [],
         "what": "Replays the 30 July contractor payment for a board vote and tests a lookback rule on 30 recorded payments."},
    ]


def sentence(text):
    return text[:1].upper() + text[1:]


def control_handle(role):
    return engine.ROLES[role]["handle"] if role in engine.ROLES else "@you"


def install(control):
    """Register add-on actions on a Control. Each is added once it has been verified."""
    control.addons["_beneficiary_check"] = payee_check
    control.addons["_side_apps"] = side_apps
    if BRIEF.exists():
        control.addons["decision_brief"] = decision_brief
        control.addons["status:decision_brief"] = lambda _: True
    return control
