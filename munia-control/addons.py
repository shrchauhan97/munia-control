"""Add-ons around the core control center. Each one is optional and says so when absent."""
from datetime import date
import json
from pathlib import Path

import engine
from engine import dmy, money

BRIEF = Path(__file__).resolve().parent / "decision_brief.json"
BACKS = {"hold": "Keep it out", "count": "Count it now"}
WORDS = ["None", "One", "Two", "Three", "Four", "All five"]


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


def control_handle(role):
    return engine.ROLES[role]["handle"] if role in engine.ROLES else "@you"


def install(control):
    """Register add-on actions on a Control. Each is added once it has been verified."""
    if BRIEF.exists():
        control.addons["decision_brief"] = decision_brief
        control.addons["status:decision_brief"] = lambda _: True
    return control
