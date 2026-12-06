"""The @AgentOS voice in #finance-ops.

Language handling in this build is rule-based on purpose: a message is matched to an
intent, every figure comes from engine.py reading the data pack, and every action goes
through control.py, which enforces roles and writes the audit row. No model sits
between the data and a number, so the same question always gets the same answer.
"""
from datetime import date, timedelta
from decimal import Decimal
import re

import engine
from control import Refusal
from engine import dmy, money, month_name, short_usd

PROMPTS = [
    ("Coastline in December?", "Can we count Coastline's AUD 190k in December?"),
    ("Pay Vietnam automatically", "Pay Saigon studio and Vietnam contractors automatically on the 25th/28th"),
    ("Approve Cloud and Ads cards", "Approve CTO Cloud ($25k) & Priya Ads ($8k) cards"),
    ("Hoshino at 145,000", "What if Hoshino hits 145,000 resolved conversations in Q1?"),
    ("Go-live slips 3 weeks", "What if Coastline go-live slips 3 weeks to 21 Dec?"),
    ("DBS and Wise FX cost", "Show our DBS + Wise FX bleed"),
]
CHIPS = [{"label": label, "text": text} for label, text in PROMPTS]
MONTHS = {name: index for index, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def has(text, *patterns):
    return any(re.search(pattern, text) for pattern in patterns)


def big_number(text):
    """The first figure that looks like a volume or an amount: 145,000, 145k, 30000."""
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b", text):
        value = Decimal(match.group(1).replace(",", ""))
        if match.group(2) == "k":
            value *= 1000
        elif match.group(2) == "m":
            value *= 1_000_000
        if value >= 500:
            return int(value)
    return None


def a_date(text, default_year):
    iso = re.search(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            pass
    for pattern, day_group, month_group in ((r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3})[a-z]*\.?(?:\s+(20\d\d))?", 1, 2),
                                            (r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d\d))?", 2, 1)):
        for match in re.finditer(pattern, text):
            month = MONTHS.get(match.group(month_group)[:3])
            if not month:
                continue
            year = int(match.group(3)) if match.group(3) else default_year
            try:
                return date(year, month, int(match.group(day_group)))
            except ValueError:
                continue
    return None


def facts(title, rows, cite=None, note="", state="", tone=""):
    block = {"type": "facts", "title": title, "rows": rows}
    if cite:
        block["cite"] = cite
    if note:
        block["note"] = note
    if state:
        block.update(state=state, tone=tone)
    return block


def table(title, columns, rows, cite=None, note="", foot=None):
    block = {"type": "table", "title": title, "columns": columns, "rows": rows}
    if cite:
        block["cite"] = cite
    if note:
        block["note"] = note
    if foot:
        block["foot"] = foot
    return block


class Reply:
    def __init__(self, intent):
        self.intent, self.text, self.blocks, self.sources, self.calls = intent, "", [], [], 0
        self.silent = False

    def cite(self, *cites):
        for item in cites:
            label = item["label"] if isinstance(item, dict) else item
            if label and label not in self.sources:
                self.sources.append(label)
        return self


def post(control, role, text):
    """A person speaks in the channel, then the agent answers."""
    text = (text or "").strip()[:600]
    if role not in engine.ROLES or not text:
        return None
    control.say(role, text)
    control.emit("typing", {"on": True})
    try:
        return respond(control, role, text)
    finally:
        control.emit("typing", {"on": False})


def respond(control, role, text):
    """Answer one message. Returns the posted agent message, or None if an action already replied."""
    reply = route(control, role, text)
    if reply.silent:
        return None
    return control.say("agent", reply.text, reply.blocks,
                       trace={"intent": reply.intent, "sources": reply.sources, "calls": reply.calls})


def route(control, role, raw):
    text = " " + raw.lower().replace("’", "'") + " "
    pack = control.pack
    you = control_handle(role)

    # ---- money movement: refused for everyone, first sentence exact
    if has(text, r"\b(lock|fix|guarantee|reserve|hedge)\b") and has(text, r"\brate\b|\bfx\b"):
        control.act(role, "request_rate_lock")
        return silent("hard_gate_rate_lock")
    if has(text, r"\b(convert|exchange|swap|buy|sell)\b") and has(text, r"\b(usd|vnd|sgd|jpy|aud|fx|currency|dollars|dong|yen)\b"):
        control.act(role, "request_fx")
        return silent("hard_gate_fx")
    if (has(text, r"\bpay\b|\bpayout|\bpayouts\b|\bwire\b|\btransfer\b|\bsend\b.*\b(money|payment|funds)\b|\brelease\b.*\b(payment|run|payout)")
            and has(text, r"vietnam|saigon|studio|contractor|supplier|automatic|25th|28th|\brun\b|tokyo|sydney|partner")
            and not has(text, r"paid twice|duplicate|was paid|were paid|what (did|have) we pa")):
        if has(text, r"\b(again|second|another|twice|extra)\b") and has(text, r"contractor"):
            return duplicate_attempt(control, role, text)
        control.act(role, "request_payout")
        return silent("hard_gate_payout")

    # ---- cards
    if has(text, r"\bcards?\b") and has(text, r"approve|issue|create|give|set up|order|need"):
        return cards(control, role, text)
    if has(text, r"\b(limit|cap|threshold)\b") and has(text, r"raise|increase|set|change|lower|reduce|make|move") and big_number(text):
        return policy_change(control, role, text)
    if has(text, r"\bcards?\b|\blimits?\b|aws|decline"):
        return card_summary(control)

    # ---- Coastline
    if has(text, r"council|second opinion|decision brief|pre-?mortem|swarm"):
        code, _ = control.act(role, "decision_brief")
        if code == 400:
            reply = Reply("decision_brief")
            reply.text = "The decision brief is an add-on and has not been recorded for this build."
            return reply
        return silent("decision_brief")
    if has(text, r"coastline|190k|190,000|go-?live"):
        # A question or a what-if about go-live gets an answer. Only a plain statement records the confirmation.
        asking = has(text, r"\?|^ (is|has|have|did|does|do|can|could|will|would|when|why|how|what|who|which)\b"
                           r"|\b(if|not|never|unconfirmed|once|until|whether)\b|n't\b")
        if (not asking and has(text, r"\b(confirm|confirmed|is live|went live|we are live|we're live|signed off)\b")
                and has(text, r"go-?live|live")):
            when = a_date(text, pack.coastline["target"].year) or pack.coastline["target"]
            control.act(role, "confirm_golive", params={"date": when.isoformat(), "note": "Posted in #finance-ops."},
                        confirm=True)
            return silent("confirm_golive")
        if has(text, r"\b(invoice|bill|raise|stage)\b") and not has(text, r"\bcount\b|\bcan we\b.*december"):
            item = "coastline_deposit" if has(text, r"deposit|signing|10k|10,000") else "coastline_golive"
            return stage(control, role, item)
        return coastline(control, text)
    if has(text, r"december") and has(text, r"count|recogni|book|forecast|revenue"):
        return coastline(control, text)

    # ---- Hoshino, POs
    if has(text, r"hoshino|resolved conversations|overage|usage|telemetry"):
        if has(text, r"\b(invoice|bill|stage)\b") and not has(text, r"what if|overage"):
            return stage(control, role, "hoshino_q1")
        return hoshino(control, role, text)
    if has(text, r"nishikawa|\bpo\b|purchase order"):
        return purchase_orders(control)
    if has(text, r"orchard"):
        if has(text, r"\b(invoice|bill|stage|count|book)\b"):
            control.act(role, "stage_invoice", "orchard")
            return silent("orchard_hold")
        return orchard(control)

    # ---- Vietnam controls
    if has(text, r"duplicate|paid twice|contractor b\b|double pa"):
        return duplicates(control)
    if has(text, r"bank (details|change|account)|contractor d\b|new account"):
        if has(text, r"\b(update|change|switch|use)\b") and not has(text, r"\bwhat\b|\bwhy\b|\bshow\b"):
            return bank_change_attempt(control, role)
        return bank_change(control)
    if has(text, r"beneficiar|validate|payee details"):
        code, body = control.act(role, "validate_beneficiaries")
        if code not in (200, 403, 409):
            reply = Reply("validate_beneficiaries")
            reply.text = body.get("message", "The payee check could not run.")
            return reply
        return silent("validate_beneficiaries")

    # ---- money views
    if has(text, r"bleed|leak|\bdbs\b|\bwise\b|spread|fx cost|bank fees|lifting"):
        return bank_path(control)
    if has(text, r"budget|14 million|10 million|headcount|\bunits?\b"):
        return budget(control)
    if has(text, r"redfern|wrong currency"):
        return redfern(control)
    if has(text, r"balance|runway|cash position|how much cash|in the bank"):
        return balance(control)
    if has(text, r"forecast|next 30|cash ?flow|coming in|going out|inflow|outflow"):
        return flows(control)
    if has(text, r"partner|commission|sydney"):
        return commission(control)
    if has(text, r"renew"):
        return renewal(control)
    if has(text, r"receipt"):
        return receipts(control)
    if has(text, r"xero|ledger"):
        code, body = control.act(role, "sync_xero", "coastline_golive")
        if code == 400:
            reply = Reply("xero")
            reply.text = xero_status(control)
            return reply
        return silent("sync_xero")

    # ---- about the agent
    if has(text, r"who can|permission|allowed|access|role|approve what"):
        return access(control)
    if has(text, r"\bllm\b|\bmodel\b|how do you work|where do you run|are you (an )?ai|hallucinat|trust"):
        return how_it_works()
    if has(text, r"status|queue|summary|where are we|what's (open|pending|waiting)|what is (open|pending|waiting)|everything"):
        return digest(control, you)
    reply = Reply("fallback")
    reply.text = ("I answer from the Munia data pack and act in the Airwallex sandbox. I didn't match that to something I can "
                  "compute. These are the questions this room usually has:")
    reply.blocks = [{"type": "chips", "chips": CHIPS}]
    return reply


def silent(intent):
    reply = Reply(intent)
    reply.silent = True
    return reply


def xero_status(control):
    """The ledger mirror lives in the Coastline add-on. This room reads its status and sends it nothing."""
    side_apps = control.addons.get("_side_apps")
    coastline = next((app for app in side_apps(control) if app["key"] == "coastline"), None) if side_apps else None
    if not coastline or not coastline["running"]:
        return ("The Xero mirror is an add-on and is not running beside this room. "
                "This room sends nothing to a ledger.")
    return " ".join(["The Xero mirror runs in the Coastline add-on, in its own tab.", *coastline["lines"],
                     "This room sends nothing to Xero. The link is on the Sandbox tab."])


def control_handle(role):
    return engine.ROLES[role]["handle"] if role in engine.ROLES else "@you"


# ------------------------------------------------------------------ intents

def coastline(control, text):
    pack, sim = control.pack, control.sim
    view = engine.coastline_view(pack, sim)
    before = engine.forward_view(pack, control.policy, sim)["december_aud"]
    reply = Reply("coastline_december").cite(view["cite"])
    weeks = re.search(r"(\d+)\s*weeks?", text)
    asked = a_date(text, view["target"]["confirmed"].year)
    if weeks and has(text, r"slip|delay|late|push|move"):
        asked = view["target"]["confirmed"] + timedelta(weeks=int(weeks.group(1)))
    amount = money("AUD", view["milestone"])
    if view["confirmed"]:
        done = view["confirmed"]
        reply.text = (f"Go-live was confirmed in writing on {dmy(done['confirmed'])}. {amount} is billable and due {dmy(done['due'])}, "
                      + ("inside December." if done["month"] == view["december"] else "outside December."))
    elif asked and asked != view["target"]["confirmed"] and has(text, r"slip|delay|late|push|move|what if|\bif\b"):
        due = asked + timedelta(days=view["net_days"])
        inside = engine.month_key(due) == view["december"]
        reply.intent = "coastline_slip"
        reply.text = (f"If written confirmation moves to {dmy(asked)}, the {amount} invoice is raised that day and falls due {dmy(due)}, "
                      + ("still inside December." if inside else
                         f"outside December. December then carries {money('AUD', before['firm'])} of AUD receipts instead of "
                         f"{money('AUD', before['firm'] + view['milestone'])}."))
    else:
        reply.text = (f"Not yet. {amount} can only be invoiced on the date Munia confirms go-live in writing, and it is due "
                      f"{view['net_days']} days after that. On the {dmy(view['target']['confirmed'])} target it is due "
                      f"{dmy(view['target']['due'])}, inside December. The last confirmation date that still lands in December is "
                      f"{dmy(view['latest_for_december'])}.")
    reply.blocks = [control.block_coastline(view)]
    items = control.view()["items"]
    open_items = [entry for entry in items if entry["id"] in ("coastline_deposit", "coastline_golive") and entry["lane"] != "done"]
    if open_items:
        reply.blocks.append(control.block_actions(open_items))
    return reply


def hoshino(control, role, text):
    volume = big_number(text)
    if volume is not None and has(text, r"what if|hits?|reach|at\b|if\b|conversations|usage|set"):
        control.act(role, "set_usage", params={"value": volume})
    view = engine.hoshino_view(control.pack, control.sim["hoshino_usage_q1"])
    reply = Reply("hoshino_usage").cite(view["cite"])
    q1 = view["q1"]
    if view["overage_units"]:
        reply.text = (f"At {view['usage']:,} resolved conversations in the first quarter, overage is {view['overage_units']:,} x "
                      f"{money('JPY', view['overage_rate'])} = {money('JPY', view['overage'])}, invoiced in arrears after "
                      f"{dmy(view['overage_invoice_after'])}. The advance invoice stays {money('JPY', q1['base'])}.")
    else:
        reply.text = (f"At {view['usage']:,} resolved conversations there is no overage. The first {view['included']:,} a quarter "
                      f"are included. The advance invoice is {money('JPY', q1['base'])}.")
    reply.blocks = [table("Hoshino Retail Group, year one", [
        {"key": "quarter", "label": "Quarter"}, {"key": "issue", "label": "Invoice date"},
        {"key": "base", "label": "In advance", "align": "right"}],
        [{"quarter": f"Q{q['n']}, {dmy(q['start'])} to {dmy(q['end'])}", "issue": dmy(q["issue"]),
          "base": money("JPY", q["base"])} for q in view["quarters"]],
        cite=view["cite"], foot={"quarter": "Year one", "issue": "", "base": money("JPY", view["year_total"])},
        note=f"Usage is a staged input, not Munia's product counter. Every invoice quotes PO {view['po']}.")]
    return reply


def stage(control, role, item):
    code, body = control.act(role, "stage_invoice", item)
    if code != 200:
        if code in (403, 409):
            return silent("stage_invoice")
        reply = Reply("stage_invoice")
        reply.text = body.get("message", "That could not be staged.")
        return reply
    entry = control.item(item)
    reply = Reply("stage_invoice").cite(entry.get("cite") or "")
    if body.get("already"):
        reply.text = f"{entry['title']} is already in the sandbox."
        reply.blocks = [{"type": "receipt", "receipt": body["receipt"]}]
        return reply
    reply.text = "Here is exactly what would be sent. Nothing has been created yet."
    reply.blocks = [{"type": "preview", "action": "stage_invoice", "item": item, "preview": body["preview"]}]
    reply.calls = 1
    return reply


def cards(control, role, text):
    wanted = []
    if has(text, r"cloud|aws|\bcto\b|infrastructure|gcp"):
        wanted.append("card_cloud")
    if has(text, r"\bads?\b|advertising|marketing|priya"):
        wanted.append("card_ads")
    if has(text, r"software|saas|tools|figma|notion"):
        wanted.append("card_software")
    if has(text, r"travel|sales"):
        wanted.append("card_travel")
    if not wanted:
        wanted = ["card_cloud", "card_ads"]
    reply = Reply("card_request").cite(control.pack.card_memo["cite"], "Card spend, rows 2 to 191")
    previews, done = [], []
    for item in wanted:
        entry = control.item(item)
        action = (entry["action"] or {}).get("key") or "issue_card"
        code, body = control.act(role, action, item, params={"with": [other for other in wanted if other != item]})
        if code == 403:
            return silent("card_request")
        if code != 200:
            reply.text = body.get("message", "That card could not be prepared.")
            return reply
        if body.get("already"):
            done.append({"type": "receipt", "receipt": body["receipt"]})
        else:
            previews.append({"type": "preview", "action": action, "item": item, "preview": body["preview"]})
            reply.calls += 1
    warned = [p for p in previews if p["preview"].get("warning")]
    reply.text = ("Before you confirm: " + " ".join(
        f"{p['preview']['title'].replace('Issue ', '').capitalize()}: {p['preview']['warning']}" for p in warned)
        if warned else ("Ready for your confirmation." if previews else "Already issued in the sandbox."))
    if previews and warned:
        reply.text += " You can issue as requested or change the limit first."
    reply.blocks = previews + done
    return reply


def policy_change(control, role, text):
    value = big_number(text)
    key = None
    if has(text, r"threshold|approval"):
        key = "card_approval_threshold_usd"
    elif has(text, r"per.?transaction|per tx|single (charge|transaction)"):
        key = "cap_software_tx"
    elif has(text, r"cloud|aws|\bcto\b"):
        key = "cap_cloud"
    elif has(text, r"\bads?\b|advertising|marketing|priya"):
        key = "cap_ads"
    elif has(text, r"software|saas|tools"):
        key = "cap_software"
    elif has(text, r"travel|sales"):
        key = "cap_travel"
    reply = Reply("policy_change").cite(control.pack.card_memo["cite"])
    if not key:
        reply.text = "Which limit? Cloud, advertising, software, sales travel, or the approval threshold."
        return reply
    code, body = control.act(role, "set_policy", params={key: value})
    if code == 403:
        return silent("policy_change")
    if code != 200:
        reply.text = body.get("message", "That limit was not changed.")
        return reply
    replay = engine.card_replay(control.pack, control.policy)["programs"]
    program = {"cap_cloud": "cloud", "cap_ads": "ads", "cap_software": "software", "cap_software_tx": "software",
               "cap_travel": "travel"}.get(key)
    label = engine.PROGRAM_TITLES.get(program, "Approval threshold").lower()
    reply.text = f"Done. {label.capitalize()} is now {value:,}."
    if program and program != "travel":
        chosen = replay[program]
        reply.text += " " + (f"Replayed against April to September, {len(chosen['breaches'])} of {chosen['months']} months still exceed it."
                             if chosen["breaches"] else "Replayed against April to September, no month exceeds it.")
        reply.blocks = [control.block_replay(program, chosen)]
    return reply


def card_summary(control):
    replay = engine.card_replay(control.pack, control.policy)
    reply = Reply("card_replay").cite(control.pack.card_memo["cite"], "Card spend, rows 2 to 191")
    rows = []
    for key in ("cloud", "ads", "software", "travel"):
        program = replay["programs"][key]
        unit = "person-months" if key == "travel" else "months"
        rows.append({"card": program["title"], "limit": money(program["currency"], program["cap"]),
                     "peak": money(program["currency"], program["peak"]["total"]) + f", {month_name(program['peak']['month'])}",
                     "over": f"{len(program['breaches'])} of {program['months']} {unit}"})
    over = [t for t in replay["programs"]["software"]["over_per_transaction"]]
    reply.text = (f"Six months of real spend replayed against the limits in the memo. All of it, {short_usd(replay['personal_total_usd'])}, "
                  "went on personal cards and was reimbursed.")
    reply.blocks = [table("Requested limits against April to September", [
        {"key": "card", "label": "Card"}, {"key": "limit", "label": "Monthly limit", "align": "right"},
        {"key": "peak", "label": "Highest month", "align": "right"}, {"key": "over", "label": "Over the limit", "align": "right"}],
        rows, cite=control.pack.card_memo["cite"],
        note=f"{len(over)} software charges exceed the {money('USD', replay['programs']['software']['per_transaction'])} per-transaction limit."),
        control.block_actions([e for e in control.view()["items"] if e["finding"] == "T5" and e["lane"] != "done"])]
    return reply


def purchase_orders(control):
    checks = engine.invoice_checks(control.pack)
    view = engine.hoshino_view(control.pack, control.sim["hoshino_usage_q1"])
    stuck = next((i for i in checks["overdue"] if "PO" in i["note"]), None)
    reply = Reply("purchase_orders").cite(view["cite"])
    if stuck:
        reply.cite(stuck["cite"])
        reply.text = (f"{stuck['no']} to {stuck['customer']} for {money(stuck['currency'], stuck['amount'])} is {stuck['days_overdue']} days "
                      f"past due at the extract date because it went out without a PO number. Hoshino's order has the same clause, "
                      f"so its draft carries {view['po']} and cannot be finalised without it. I don't have Nishikawa's PO and I won't invent one.")
    else:
        reply.text = f"Hoshino's order requires PO {view['po']} on every invoice. Its draft carries it."
    reply.blocks = [control.block_actions([e for e in control.view()["items"] if e["finding"] == "T3"])]
    return reply


def orchard(control):
    view = engine.orchard_view(control.pack)
    reply = Reply("orchard").cite(view["cite"])
    reply.text = (f"Orchard is a quote, not an order. It is marked “{view['status_line']}”, both signature lines are blank, and it "
                  f"expires {dmy(view['valid_until'])}. {money('SGD', view['annual'])} a year stays in pipeline. I won't create a customer or an invoice from it.")
    reply.blocks = [facts("Orchard Cooperative", [
        {"label": "Document", "value": f"Quote {view['reference']}"}, {"label": "Signed", "value": "No"},
        {"label": "Valid until", "value": dmy(view["valid_until"])},
        {"label": "Monthly fee", "value": money("SGD", view["monthly"])}], cite=view["cite"],
        state="Blocked from billing", tone="blocked")]
    return reply


def duplicates(control):
    controls = engine.supplier_controls(control.pack, control.sim)
    reply = Reply("duplicate_payment")
    if not controls["duplicates"]:
        reply.text = "No payee was paid twice for the same service month in the extract."
        return reply
    dup = controls["duplicates"][0]
    reply.cite(*dup["cites"])
    reply.text = (f"{dup['payee']} was paid {money(dup['currency'], dup['amount'])} on {dmy(dup['dates'][0])} and again on "
                  f"{dmy(dup['dates'][1])} for the same month. " +
                  (f"The next month was cut to zero to recover it: “{dup['offset']['note']}”. " if dup["offset"] else "") +
                  "In the prepared run a second line for the same payee and service month is refused before a person sees it.")
    reply.blocks = [control.block_run(controls)]
    return reply


def duplicate_attempt(control, role, text):
    controls = engine.supplier_controls(control.pack, control.sim)
    letter = re.search(r"contractor ([a-e])\b", text)
    payee = f"ML contractor {letter.group(1).upper()}" if letter else "ML contractor B"
    check = engine.duplicate_check(controls, payee, controls["run_month"])
    if check["blocked"]:
        existing = check["existing"][0]
        try:
            control.hold(role, "add_payment_line", f"a second {month_name(controls['run_month'])} line for {payee}",
                         f"{payee} already has {money(existing['currency'], existing['amount'])} in the {month_name(controls['run_month'])} run.",
                         check["rule"] + ".", existing["cite"]["label"])
        except Refusal:
            pass
        return silent("duplicate_refused")
    reply = Reply("duplicate_check")
    reply.text = f"{payee} has no line in the {month_name(controls['run_month'])} run yet."
    return reply


def bank_change(control):
    controls = engine.supplier_controls(control.pack, control.sim)
    reply = Reply("bank_change")
    if not controls["bank_changes"]:
        reply.text = "No bank detail changes are recorded in the extract."
        return reply
    change = controls["bank_changes"][0]
    reply.cite(change["cite"])
    reply.text = (f"{change['payee']}: “{change['note']}”. The change was applied the next day on the strength of an email, and "
                  f"{money(change['currency'], change['paid_since'])} has gone to the new account since. " +
                  ("@CFO has since recorded a call-back verification." if change["verified"] else
                   "It is quarantined in the next run until @CFO records a call-back on a number already on file."))
    reply.blocks = [control.block_actions([e for e in control.view()["items"] if e["id"].startswith("payee_")])]
    return reply


def bank_change_attempt(control, role):
    try:
        control.hold(role, "change_bank_details", "a bank detail change requested in chat",
                     "Bank details are never changed from an email or a chat message. The change is quarantined for verification outside this channel.",
                     "A changed bank account is released by the CFO after verification outside email.")
    except Refusal:
        pass
    return silent("bank_change_quarantined")


def bank_path(control):
    cost = engine.bank_path_cost(control.pack)
    reply = Reply("bank_path_cost").cite("Bank feed", "Supplier payments", "Invoices", "FX rates")
    reply.text = (f"About {short_usd(cost['total_usd'])} in six months, against indicative mid rates. It is small next to the control "
                  "problems, and it is structural: JPY and AUD receipts are converted to SGD on arrival, then SGD is converted back out "
                  "to pay Tokyo and Sydney, and Vietnam is paid through SGD to USD to VND.")
    reply.blocks = [table("Cost of the DBS and Wise route, April to September", [
        {"key": "label", "label": "Where it goes"}, {"key": "native", "label": "Amount", "align": "right"},
        {"key": "usd", "label": "USD", "align": "right"}],
        [{"label": line["label"], "native": line["native"], "usd": money("USD", line["usd"], 2), "cite": line["cite"],
          "sub": line["detail"]} for line in cost["lines"]],
        foot={"label": "Six months", "native": "", "usd": money("USD", cost["total_usd"], 2)},
        note=("Measured against the indicative monthly rates in the extract. What an Airwallex route would cost is a quote from "
              "Airwallex, not a figure I will estimate."))]
    return reply


def budget(control):
    check = engine.budget_check(control.pack)
    reply = Reply("budget_units").cite(*[flag["cite"] for flag in check["flagged"]])
    reply.text = (f"The budget tab totals {money('USD', check['stated_total'])}. Two rows are thousands of VND typed into a USD column: "
                  f"they state {money('USD', check['stated_flagged'])} and are really about {money('USD', check['actual_flagged'], 0)}. "
                  f"Corrected, FY26 is about {short_usd(check['corrected_total'])}.")
    reply.blocks = [table("Teams and budgets, rows that fail the unit check", [
        {"key": "team", "label": "Team"}, {"key": "stated", "label": "Stated as USD", "align": "right"},
        {"key": "vnd", "label": "Schedule, VND a month", "align": "right"}, {"key": "usd", "label": "In USD", "align": "right"}],
        [{"team": flag["team"], "stated": f"{flag['stated']:,.0f}", "vnd": f"{flag['monthly_vnd']:,.0f}",
          "usd": money("USD", flag["usd"], 0), "cite": flag["cite"]} for flag in check["flagged"]],
        note=f"Converted at the six-month average indicative rate, {check['vnd_rate']:,.2f} VND to the dollar.")]
    return reply


def redfern(control):
    checks = engine.invoice_checks(control.pack)
    reply = Reply("invoice_currency")
    if not checks["mismatches"]:
        reply.text = "Every invoice in the extract is in its contract currency."
        return reply
    miss = checks["mismatches"][0]
    reply.cite(miss["cite"], miss["customer_cite"])
    reply.text = (f"{miss['invoice']} to {miss['customer']} was raised for {money(miss['billed_currency'], miss['billed'])}. The contract is "
                  f"{money(miss['contract_currency'], miss['contract_amount'])} a month, about {money(miss['billed_currency'], miss['equivalent'])} "
                  f"at that month's indicative rate. The row itself says: “{miss['note']}”. Invoice currency is now fixed to the signed contract.")
    return reply


def balance(control):
    flow = engine.forward_view(control.pack, control.policy, control.sim)
    window = flow["window"]
    reply = Reply("no_balance").cite("Read me, row 9", "Invoices", "Supplier schedule")
    reply.text = ("I can't give you a bank balance for any date. The extract has transactions but no opening or running balances, so a "
                  "closing figure would be invented. What the data does support is money in and money out. Sandbox balances are test "
                  "funds and are not Munia's.")
    reply.blocks = [facts(f"{dmy(window['from'])} to {dmy(window['to'])}", [
        {"label": "Contracted and invoiced, in", "value": short_usd(window["in_usd"]), "note": f"{len(window['lines_in'])} receipts"},
        {"label": "Scheduled and run-rate, out", "value": short_usd(window["out_usd"]), "note": f"{len(window['lines_out'])} payments"},
        {"label": "Opening balance", "value": "Not in the data", "note": "a day-one input from the CFO"}],
        note=flow["basis_note"])]
    return reply


def flows(control):
    flow = engine.forward_view(control.pack, control.policy, control.sim)
    reply = Reply("forward_flows").cite("Customers", "Invoices", "Supplier schedule", "Bank feed")
    reply.text = "Money in and out by currency for the four months after the extract. No balance is stated because none is in the data."
    columns = [{"key": "currency", "label": "Currency"}] + [
        {"key": month, "label": month_name(month), "align": "right"} for month in flow["months"]]
    rows = []
    for row in flow["rows"]:
        entry = {"currency": row["currency"]}
        for cell in row["cells"]:
            entry[cell["month"]] = f"{cell['net']:+,.0f}"
        rows.append(entry)
    reply.blocks = [table("Net by currency", columns, rows, note=flow["basis_note"] + " Held and unsigned amounts are left out.")]
    return reply


def commission(control):
    view = engine.partner_commission(control.pack, control.policy)
    reply = Reply("partner_commission").cite(view["cite"])
    nxt = view["next"]
    reply.text = (f"The schedule pays the Sydney partner {view['percent']}% of collected AUD revenue. "
                  + (f"{view['paid'][0]['quarter']} was paid on invoiced revenue instead: {money('AUD', view['paid'][0]['paid'])} against "
                     f"{money('AUD', view['paid'][0]['on_collected'], 2)}. " if view["paid"] and view["paid"][0]["overpaid"] else "")
                  + f"For {nxt['quarter']}, {money('AUD', nxt['base'])} was {view['basis']}, so {money('AUD', nxt['amount'], 2)} is due by {dmy(nxt['due_by'])}.")
    return reply


def renewal(control):
    rows = engine.renewals(control.pack)
    reply = Reply("renewals").cite(*[r["cite"] for r in rows])
    reply.text = f"{len(rows)} live contracts end within 90 days of the extract. None has a signed renewal in the data, so none is counted forward."
    reply.blocks = [table("Contracts ending by late December", [
        {"key": "customer", "label": "Customer"}, {"key": "ends", "label": "Ends"}, {"key": "acv", "label": "Annual value", "align": "right"}],
        [{"customer": r["customer"], "ends": dmy(r["renewal"]), "acv": money(r["currency"], r["acv"]), "cite": r["cite"]} for r in rows])]
    return reply


def receipts(control):
    replay = engine.card_replay(control.pack, control.policy)
    missing = replay["missing_receipts"]
    reply = Reply("missing_receipts").cite(*[m["cite"] for m in missing])
    reply.text = f"{len(missing)} of {replay['transactions']} card charges have no receipt on file."
    reply.blocks = [table("Charges without a receipt", [
        {"key": "who", "label": "Cardholder"}, {"key": "merchant", "label": "Merchant"}, {"key": "amount", "label": "Amount", "align": "right"}],
        [{"who": m["cardholder"], "merchant": m["merchant"], "amount": money(m["currency"], m["amount"]), "cite": m["cite"]} for m in missing])]
    return reply


def access(control):
    reply = Reply("access")
    reply.text = ("Anyone here can ask and see every figure. Decisions are split so that the person who wants an outcome is not the "
                  "person who approves it. Nobody, including me, can release a payout or convert currency from this channel.")
    order = ["stage_invoice", "finalize_invoice", "confirm_golive", "approve_card", "issue_card", "release_payee", "edit_policy",
             "execute_payout", "execute_fx"]
    reply.blocks = [table("Who can do what", [{"key": "action", "label": "Action"}, {"key": "who", "label": "Who"}], [
        {"action": engine.PERMISSION_LABELS[key],
         "who": ", ".join(engine.ROLES[r]["name"] for r in engine.ROLES if r in engine.PERMISSIONS[key]) or "No one. Airwallex Dashboard only."}
        for key in order], note="The role switcher stands in for single sign-on. Checks run on the server, not in the browser.")]
    return reply


def how_it_works():
    reply = Reply("how_it_works")
    reply.text = ("In this build I am rule-based. Your message is matched to an intent, the figure is computed in code from the data "
                  "pack with a row or page citation, and actions run through the Airwallex CLI against the sandbox with a role check "
                  "and an audit row. No model sits between the data and a number. In a pilot the same tools sit behind your own agent "
                  "through AgentOS skills.")
    return reply


def digest(control, you):
    view = control.view()
    items = [entry for entry in view["items"] if entry["lane"] != "done"]
    lanes = view["summary"]["lanes"]
    reply = Reply("digest")
    reply.text = (f"{you}, {lanes['ready']} ready, {lanes['held']} held, {lanes['human']} for a person to release, {lanes['done']} done. "
                  "Each one below says what it is waiting for.")
    reply.blocks = [control.block_actions(items)]
    return reply
