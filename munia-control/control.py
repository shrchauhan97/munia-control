"""The control center core: state, roles, decisions and the sandbox flows.

Three kinds of refusal exist and each leaves an audit row:
  BLOCKED_403        the role may not take the action (segregation of duties)
  HELD_BY_POLICY     the role may, but a rule holds the item until evidence exists
  HARD_GATE_REFUSAL  nobody may: the agent does not move money or fix a rate
An approved action is previewed first (payload plus a real --dry-run), then sent
with --confirm, and the receipt carries the Airwallex ID and the request_id.
"""
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import queue
import re
import threading

import datapack
import engine
from awx import Airwallex, new_request_id, now
from engine import dmy, money, month_name
from store import Store

TAG = {"munia_demo": "control-center"}
AGENT = "agent"

RULES = {
    "approve_card": ("Any card above the approval threshold needs CFO approval before it is issued.", "CFO card memo, page 1"),
    "issue_card": ("Cards at or below the threshold are issued by Finance.", "CFO card memo, page 1"),
    "stage_invoice": ("Billing drafts are prepared by Finance.", ""),
    "finalize_invoice": ("Finalising an invoice cannot be undone, so it is the CFO's decision.", ""),
    "confirm_golive": ("Go-live is confirmed in writing by the delivery owner, not by whoever wants the revenue.",
                       "Coastline order form, page 1"),
    "release_payee": ("A changed bank account is released by the CFO after verification outside email.", ""),
    "validate_beneficiaries": ("Payee checks are run by Finance.", ""),
    "edit_policy": ("Policy limits are owned by the CFO.", "CFO card memo, page 1"),
    "sync_xero": ("Ledger drafts are mirrored by Finance.", ""),
    "record_usage": ("Usage readings are sent by Finance or Engineering.", "Hoshino order form, page 1"),
}
ACTION_WORDS = {
    "approve_card": "approve a card above the threshold", "issue_card": "issue a card",
    "stage_invoice": "stage an invoice", "finalize_invoice": "finalise an invoice",
    "confirm_golive": "confirm go-live", "release_payee": "release a changed bank account",
    "validate_beneficiaries": "run payee checks", "edit_policy": "change policy limits",
    "sync_xero": "mirror a draft to Xero", "record_usage": "send a usage reading",
}
CARDHOLDERS = {
    "cloud": ("cto", "munia-cto@example.invalid"),
    "ads": ("marketing", "munia-marketing@example.invalid"),
    "software": ("finance", "munia-finance@example.invalid"),
}


class Refusal(Exception):
    """An action that did not go ahead. `status` is the HTTP status the API returns."""

    def __init__(self, status, decision, message, **extra):
        super().__init__(message)
        self.status, self.decision, self.message, self.extra = status, decision, message, extra

    def body(self):
        return dict(self.extra, ok=False, decision=self.decision, message=self.message)


def plain(value):
    """Engine values to JSON: Decimal to number, date to ISO text."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(item) for item in value]
    return value


def handle(role):
    return engine.ROLES[role]["handle"] if role in engine.ROLES else "@AgentOS"


def handles(roles):
    names = [engine.ROLES[r]["handle"] for r in engine.ROLES if r in roles]
    return " or ".join(names)


class Control:
    def __init__(self, folder, runner=None, offline=False, pack=None, seed=True):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.pack = pack or datapack.load()
        self.store = Store(self.folder / "state.db")
        self.awx = Airwallex(self.folder / "last_live_snapshot.json", runner=runner, offline=offline,
                             on_call=self.store.log_call)
        self.lock = threading.RLock()
        self.listeners = []
        self.version = 0
        self.pending = {}
        self._view = None
        self._sandbox = None
        self._cleaning = set()
        self.addons = {}
        if seed and not self.store.messages():
            self.seed()

    # ------------------------------------------------------------ state
    @property
    def policy(self):
        return self.store.get("policy") or engine.default_policy(self.pack)

    @property
    def sim(self):
        return dict(engine.default_sim(), **(self.store.get("sim") or {}))

    @property
    def staged(self):
        return self.store.get("staged") or {}

    def changed(self, kind="state", payload=None):
        with self.lock:
            self.version += 1
            self._view = None
            version = self.version
        self.emit(kind, dict(payload or {}, version=version))

    def emit(self, kind, payload):
        for listener in list(self.listeners):
            try:
                listener.put_nowait((kind, payload))
            except queue.Full:
                pass

    def listen(self):
        listener = queue.Queue(maxsize=200)
        self.listeners.append(listener)
        return listener

    def unlisten(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def view(self):
        with self.lock:
            if self._view is None:
                policy, sim, staged = self.policy, self.sim, self.staged
                findings, items = engine.build_findings(self.pack, policy, sim, staged)
                self._view = {
                    "findings": findings, "items": items,
                    "summary": engine.summary(self.pack, sim, findings, items),
                    "board": engine.board(self.pack, policy, sim),
                }
            return self._view

    def item(self, identifier):
        for entry in self.view()["items"]:
            if entry["id"] == identifier:
                return entry
        raise Refusal(404, "RECORDED", "That item is not in the release queue.")

    def state(self):
        view = self.view()
        return plain({
            "version": self.version, "epoch": self.store.epoch,
            "meta": {"as_of": self.pack.as_of, "company": "Munia Labs", "awx": self.awx.status(),
                     "addons": self.addon_status()},
            "roles": engine.ROLES,
            "permissions": {key: sorted(value) for key, value in engine.PERMISSIONS.items()},
            "permission_labels": engine.PERMISSION_LABELS,
            "policy": self.policy, "policy_default": engine.default_policy(self.pack), "sim": self.sim,
            "summary": view["summary"], "findings": view["findings"], "items": view["items"],
            "board": view["board"], "messages": self.store.messages(), "audit": self.store.audit_rows(),
            "objects": self.store.objects(), "disclaimer": engine.FX_DISCLAIMER,
        })

    # ------------------------------------------------------------ channel
    def say(self, role, text="", blocks=None, trace=None):
        body = {"text": text, "blocks": blocks or []}
        if trace:
            body["trace"] = trace
        message = self.store.add_message(role, plain(body))
        self.changed("message", {"id": message["id"]})
        return message

    def seed(self):
        """The opening thread: the CEO wants speed, the CFO wants proof."""
        view = self.view()
        coastline = engine.coastline_view(self.pack, self.sim)
        controls = engine.supplier_controls(self.pack, self.sim)
        cloud = engine.card_replay(self.pack, self.policy)["programs"]["cloud"]
        self.store.add_message("ceo", {"text": (
            "Board pack goes out Friday. I want Coastline's AUD 190k in December and I want Vietnam paid automatically "
            "from now on. Can we switch both on today?"), "blocks": []})
        self.store.add_message("cfo", {"text": (
            "Not on my watch until I've seen what the contract says. And nothing leaves the account without a person "
            "releasing it. @AgentOS, where do those two actually stand?"), "blocks": []})
        self.store.add_message(AGENT, plain({
            "text": "Both are prepared. Neither can go the way it was asked.",
            "blocks": [self.block_coastline(coastline), self.block_run(controls)],
            "trace": {"intent": "opening_brief", "sources": [coastline["cite"]["label"], controls["studio_cite"]["label"]],
                      "calls": 0}}))
        self.store.add_message("cto", {"text": (
            "Separate thing. I need the AWS card before the 1st, USD 25k like the memo says."), "blocks": []})
        self.store.add_message(AGENT, plain({
            "text": (f"{money('USD', cloud['cap'])} a month is above the {money('USD', self.policy['card_approval_threshold_usd'])} "
                     "threshold, so it waits for @CFO. One thing before anyone approves it:"),
            "blocks": [self.block_replay("cloud", cloud), self.block_actions([find_item(view["items"], "card_cloud")])],
            "trace": {"intent": "card_request", "sources": [self.pack.card_memo["cite"]["label"], "Card spend, rows 2 to 191"],
                      "calls": 0}}))

    # --------------------------------------------------------------- blocks
    def block_coastline(self, view):
        rows = [
            {"label": "Held invoice", "value": money("AUD", view["milestone"]), "note": "subscription and go-live instalment"},
            {"label": "If go-live is confirmed 30 Nov", "value": f"due {dmy(view['target']['due'])}", "note": "inside December"},
            {"label": "If it slips three weeks", "value": f"due {dmy(view['slip']['due'])}", "note": "outside December"},
            {"label": "Last day to confirm for December", "value": dmy(view["latest_for_december"]), "note": f"net {view['net_days']} days"},
        ]
        if view["confirmed"]:
            rows.insert(1, {"label": "Go-live confirmed", "value": dmy(view["confirmed"]["confirmed"]),
                            "note": f"due {dmy(view['confirmed']['due'])}"})
        return {"type": "facts", "title": "Forecast: Coastline Health", "rows": rows, "cite": view["cite"],
                "state": "Go-live confirmed" if view["confirmed"] else "Held for go-live proof",
                "tone": "ready" if view["confirmed"] else "held"}

    def block_run(self, controls):
        return {"type": "run", "title": f"Payment update: Vietnam, {month_name(controls['run_month'])}",
                "lines": [{"payee": line["payee"], "amount": line["amount"], "currency": line["currency"],
                           "due": line["due"], "flags": [flag["text"] for flag in line["flags"]], "state": line["state"]}
                          for line in controls["lines"]],
                "total": controls["total"], "currency": "VND", "cite": controls["studio_cite"],
                "state": "Human release only", "tone": "human"}

    def block_replay(self, key, program):
        return {"type": "replay", "title": f"Six months of real spend against {money(program['currency'], program['cap'])}",
                "key": key, "currency": program["currency"], "cap": program["cap"],
                "series": [{"month": s["month"], "total": s["total"], "over": s["over"]} for s in program["series"]],
                "note": (f"{len(program['breaches'])} of {program['months']} months "
                         f"{'goes' if len(program['breaches']) == 1 else 'go'} over this limit. The charge that crosses it is declined."
                         if program["breaches"] else "No month goes over this limit.")}

    @staticmethod
    def block_actions(items):
        return {"type": "actions", "items": [
            {"id": entry["id"], "title": entry["title"], "amount": entry["amount"], "state": entry["state"],
             "lane": entry["lane"], "action": entry["action"]} for entry in items if entry]}

    # --------------------------------------------------------------- guards
    def guard(self, role, permission, subject, cite="", also=()):
        """Role check. `also` lists further subjects refused in the same breath, one audit row each."""
        if role not in engine.ROLES:
            raise Refusal(400, "RECORDED", "Unknown role.")
        if engine.can(role, permission):
            return
        rule, default_cite = RULES.get(permission, ("", ""))
        if permission in ("approve_card", "issue_card"):
            rule = rule.replace("the approval threshold", f"{money('USD', self.policy['card_approval_threshold_usd'])} a month")
        needs = sorted(engine.PERMISSIONS[permission])
        audit_id = None
        for each in [subject, *also]:
            row = self.store.audit(role, permission, "BLOCKED_403", subject=each, rule_cited=rule,
                                   source_citation=cite or default_cite,
                                   detail=f"{handle(role)} tried to {ACTION_WORDS.get(permission, permission)}. Needs {handles(needs)}.")
            audit_id = audit_id or row
        if also:
            subject = " and ".join([subject, *also])
        waiting = "are waiting for you" if also else "is waiting for you"
        message = f"{handle(role)}, I can't do that for you. {rule} {handles(needs)}, {subject} {waiting}."
        self.say(AGENT, message, [{
            "type": "denied", "role": role, "action": ACTION_WORDS.get(permission, permission), "subject": subject,
            "rule": rule, "needs": needs, "cite_label": cite or default_cite, "audit_id": audit_id}],
            trace={"intent": "role_check", "sources": [cite or default_cite] if (cite or default_cite) else [], "calls": 0})
        self.changed()
        raise Refusal(403, "BLOCKED_403", message, rule=rule, needs=needs, audit_id=audit_id, subject=subject)

    def hold(self, role, action, subject, reason, rule, cite=""):
        audit_id = self.store.audit(role, action, "HELD_BY_POLICY", subject=subject, rule_cited=rule,
                                    source_citation=cite, detail=reason)
        self.say(AGENT, f"{handle(role)}, {subject} is held. {reason}", [{
            "type": "held", "subject": subject, "reason": reason, "rule": rule, "cite_label": cite, "audit_id": audit_id}],
            trace={"intent": "policy_hold", "sources": [cite] if cite else [], "calls": 0})
        self.changed()
        raise Refusal(409, "HELD_BY_POLICY", reason, rule=rule, audit_id=audit_id, subject=subject)

    def hard_gate(self, role, kind, subject, extra_blocks=None, then=""):
        sentence = engine.HARD_GATE[kind]
        audit_id = self.store.audit(role, "execute_fx" if kind in ("fx", "rate_lock") else "execute_payout",
                                    "HARD_GATE_REFUSAL", subject=subject,
                                    rule_cited="The agent does not move money, convert currency or fix a rate.",
                                    source_citation="AgentOS manage-cashflow skill", detail=sentence)
        blocks = [{"type": "gate", "sentence": sentence, "audit_id": audit_id}] + (extra_blocks or [])
        self.say(AGENT, (sentence + (" " + then if then else "")).strip(), blocks,
                 trace={"intent": "hard_gate_" + kind, "sources": ["AgentOS manage-cashflow skill"], "calls": 0})
        self.changed()
        return {"ok": False, "decision": "HARD_GATE_REFUSAL", "message": sentence, "audit_id": audit_id}

    # -------------------------------------------------------------- actions
    def act(self, role, action, item=None, params=None, confirm=False):
        """Entry point for every button and every agent-routed request. Returns (HTTP status, JSON body)."""
        status, body = self._act(role, action, item, params or {}, confirm)
        return status, plain(body)

    def _act(self, role, action, item, params, confirm):
        if action in ("request_payout", "execute_payout"):
            controls = engine.supplier_controls(self.pack, self.sim)
            return 403, self.hard_gate(role, "payout", f"Vietnam supplier run, {month_name(controls['run_month'])}",
                                       [self.block_run(controls)],
                                       "The run is prepared and checked below for a person to release.")
        if action in ("request_fx", "execute_fx"):
            return 403, self.hard_gate(role, "fx", "Currency conversion", [self.block_fx()],
                                       "Here is the indicative rate for whoever does.")
        if action == "request_rate_lock":
            return 403, self.hard_gate(role, "rate_lock", "Rate lock", [self.block_fx()])
        if action == "reset":
            return 200, self.reset(role)
        try:
            if action == "set_policy":
                return 200, self.set_policy(role, params)
            if action == "set_usage":
                return 200, self.set_usage(role, params.get("value"))
            if action == "confirm_golive":
                return 200, self.confirm_golive(role, params.get("date"), params.get("note", ""), confirm)
            if action == "release_payee":
                return 200, self.release_payee(role, item, confirm)
            if action == "validate_beneficiaries":
                return 200, self.validate_beneficiaries(role)
            if action in ("stage_invoice", "finalize_invoice"):
                return 200, self.invoice_action(role, action, item, confirm)
            if action in ("approve_card", "issue_card"):
                return 200, self.card_action(role, item, confirm, params.get("with") or ())
            if action in self.addons:
                return 200, self.addons[action](self, role, item, params, confirm)
        except Refusal as refusal:
            return refusal.status, refusal.body()
        return 400, {"ok": False, "message": "Unknown action."}

    # --- policy and staged inputs
    def set_policy(self, role, changes):
        self.guard(role, "edit_policy", "the policy change")
        try:
            policy, changed = engine.clean_policy(changes, self.policy)
        except ValueError as problem:
            raise Refusal(400, "RECORDED", str(problem))
        if not changed:
            return {"ok": True, "changed": []}
        before = self.policy
        self.store.put("policy", policy)
        for key in changed:
            self.store.audit(role, "edit_policy", "APPROVED", subject=key, rule_cited=RULES["edit_policy"][0],
                             detail=f"{key}: {before[key]} to {policy[key]}")
        self.pending.clear()
        self.changed()
        return {"ok": True, "changed": changed, "policy": policy}

    def set_usage(self, role, value):
        self.guard(role, "ask", "the usage what-if")
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise Refusal(400, "RECORDED", "Usage is a whole number of resolved conversations.")
        if not 0 <= value <= 1_000_000:
            raise Refusal(400, "RECORDED", "Usage must be between 0 and 1,000,000.")
        sim = self.sim
        sim["hoshino_usage_q1"] = value
        self.store.put("sim", sim)
        self.changed()
        return {"ok": True, "hoshino": plain(engine.hoshino_view(self.pack, value))}

    def confirm_golive(self, role, when, note="", confirm=False):
        coastline = engine.coastline_view(self.pack, self.sim)
        subject = "Coastline go-live confirmation"
        self.guard(role, "confirm_golive", subject, coastline["cite"]["label"])
        try:
            confirmed = date.fromisoformat(when) if when else coastline["target"]["confirmed"]
        except (TypeError, ValueError):
            raise Refusal(400, "RECORDED", "The confirmation date must be a real date.")
        if confirmed < coastline["effective"]:
            raise Refusal(400, "RECORDED", "Go-live cannot be before the order was signed.")
        sim = dict(self.sim, golive_confirmed=True, golive_date=confirmed.isoformat())
        after = engine.coastline_view(self.pack, sim)
        in_december = after["confirmed"]["month"] == after["december"]
        if not confirm:
            return {"ok": True, "preview": {
                "kind": "golive", "title": "Post written go-live confirmation", "total": plain(after["milestone"]),
                "currency": "AUD", "definition": coastline["definition"],
                "options": [dict(coastline["target"], label="Target date", in_december=True),
                            dict(coastline["slip"], label="Three-week slip", in_december=False)],
                "chosen": dict(after["confirmed"], in_december=in_december),
                "latest_for_december": coastline["latest_for_december"], "net_days": coastline["net_days"],
                "steps": ["Record the written confirmation with its date, under Ops",
                          f"Release the {money('AUD', after['milestone'])} invoice from hold so the CFO can stage it"],
                "confirm_label": "Record confirmation", "cite": coastline["cite"]}}
        self.store.put("sim", sim)
        self.changed()
        self.store.audit(role, "confirm_golive", "APPROVED", subject=subject, rule_cited=RULES["confirm_golive"][0],
                         source_citation=coastline["cite"]["label"],
                         detail=f"Written confirmation dated {dmy(confirmed)}. {note}".strip())
        self.pending.clear()
        self.say(AGENT, (f"Go-live confirmation recorded for {dmy(confirmed)}. {money('AUD', after['milestone'])} is now billable "
                         f"and falls due {dmy(after['confirmed']['due'])}, "
                         + ("inside December." if in_december else "outside December.")
                         + " @CFO, the draft is ready to stage."),
                 [self.block_coastline(after), self.block_actions([find_item(self.view()["items"], "coastline_golive")])],
                 trace={"intent": "golive_confirmed", "sources": [coastline["cite"]["label"]], "calls": 0})
        return {"ok": True, "coastline": plain(after)}

    def release_payee(self, role, item, confirm):
        entry = self.item(item)
        change = next((c for c in engine.supplier_controls(self.pack, self.sim)["bank_changes"]
                       if ("payee_" + slug(c["payee"])) == item), None)
        if not change:
            raise Refusal(404, "RECORDED", "No bank change is waiting on that payee.")
        self.guard(role, "release_payee", f"{change['payee']}'s changed bank account", change["cite"]["label"])
        if change["verified"]:
            return {"ok": True, "already": True}
        if not confirm:
            return {"ok": True, "preview": {
                "kind": "attest", "title": f"Release {change['payee']}'s new bank details",
                "statement": ("I confirmed the new account with the contractor on a phone number already on file, "
                              "not one taken from the email that asked for the change."),
                "facts": [{"label": "Requested by", "value": "Email, 21 Aug"},
                          {"label": "Paid to the new account since", "value": money(change["currency"], change["paid_since"])}],
                "confirm_label": "Record verification", "cite": change["cite"]}}
        sim = self.sim
        sim["verified_payees"] = sorted(set(sim.get("verified_payees", [])) | {change["payee"]})
        self.store.put("sim", sim)
        self.store.audit(role, "release_payee", "APPROVED", subject=change["payee"], rule_cited=RULES["release_payee"][0],
                         source_citation=change["cite"]["label"], detail="CFO attested call-back verification on a number already on file.")
        self.say(AGENT, f"{change['payee']} is released for the next run. The verification is on the audit log under @CFO.",
                 trace={"intent": "payee_released", "sources": [change["cite"]["label"]], "calls": 0})
        return {"ok": True, "item": plain(entry)}

    # --- FX context
    def block_fx(self):
        controls = engine.supplier_controls(self.pack, self.sim)
        result = self.awx.call(("conversion-rates", "get-current"),
                               flags={"--buy-currency": "VND", "--sell-currency": "USD", "--sell-amount": 1000}, account=True)
        rows = [{"label": "October run", "value": money("VND", controls["total"]), "note": f"{len(controls['lines'])} payees"}]
        if result["ok"]:
            rate = Decimal(str(result["data"].get("rate")))
            rows += [{"label": "Indicative USD to VND", "value": f"{rate:,.2f}",
                      "note": "Airwallex sandbox" + (", cached" if result["mode"] == "cached" else ", live")},
                     {"label": "USD needed at that rate", "value": money("USD", engine.q2(controls["total"] / rate)),
                      "note": "indicative, before any fee"}]
        else:
            rows.append({"label": "Indicative rate", "value": "Unavailable", "note": result.get("error", "")})
        return {"type": "facts", "title": "Indicative rate", "rows": rows, "note": engine.FX_DISCLAIMER,
                "cite": {"kind": "sandbox", "label": "Airwallex sandbox, conversion-rates get-current"},
                "call": call_summary(result)}

    # --- invoices
    def invoice_spec(self, item):
        """Customer, lines and terms for one billable item, all from the signed order forms."""
        pack, sim = self.pack, self.sim
        if item == "hoshino_q1":
            order, view = pack.hoshino, engine.hoshino_view(pack, sim["hoshino_usage_q1"])
            first = view["q1"]
            return {
                "customer_ref": "customer:hoshino", "currency": "JPY", "days": order["net_days"], "po": order["po"],
                "customer": {"type": "BUSINESS", "name": order["customer"], "email": order["ap_email"],
                             "default_billing_currency": "JPY",
                             "address": {"country_code": "JP", "street": order["address"][:120]}},
                "memo": (f"Purchase order {order['po']}. Order form {order['reference']}. Platform subscription "
                         f"{dmy(first['start'])} to {dmy(first['end'])}, quarterly in advance. Amounts exclude Japanese consumption tax."),
                "lines": [{"product": "platform", "model": "PER_UNIT", "amount": first["months"][0], "quantity": 3,
                           "description": f"Platform subscription, monthly fee, {dmy(first['start'])} to {dmy(first['end'])}"}],
                "total": first["base"], "reference": order["reference"], "cite": order["cite"],
                "tax_note": "Japanese consumption tax is not added. Tax treatment is the CFO's call."}
        if item in ("coastline_deposit", "coastline_golive"):
            order, view = pack.coastline, engine.coastline_view(pack, sim)
            base = {"customer_ref": "customer:coastline", "currency": "AUD", "days": order["net_days"], "po": None,
                    "customer": {"type": "BUSINESS", "name": order["customer"], "email": order["email"],
                                 "default_billing_currency": "AUD",
                                 "address": {"country_code": "AU", "street": order["address"][:120]}},
                    "reference": order["reference"], "cite": order["cite"],
                    "tax_note": "GST is not added. Tax treatment is the CFO's call."}
            if item == "coastline_deposit":
                return dict(base, memo=(f"Order form {order['reference']}. Implementation fee, instalment due on the "
                                        f"Effective Date, {dmy(order['effective'])}. Amounts exclude GST."),
                            lines=[{"product": "implementation", "model": "FLAT", "amount": order["on_signing"], "quantity": 1,
                                    "description": "Implementation fee, 50% due on signing"}], total=order["on_signing"])
            confirmed = view["confirmed"]["confirmed"] if view["confirmed"] else None
            return dict(base, memo=(f"Order form {order['reference']}. Go-live confirmed in writing"
                                    + (f" on {dmy(confirmed)}" if confirmed else "") + ". Amounts exclude GST."),
                        lines=[{"product": "platform", "model": "FLAT", "amount": order["subscription"], "quantity": 1,
                                "description": "Annual platform subscription"},
                               {"product": "implementation", "model": "FLAT", "amount": order["on_golive"], "quantity": 1,
                                "description": "Implementation fee, 50% due at go-live"}],
                        total=order["subscription"] + order["on_golive"])
        return None

    def invoice_action(self, role, action, item, confirm):
        entry = self.item(item)
        subject = entry["title"]
        cite = (entry.get("cite") or {}).get("label", "")
        if role not in engine.ROLES:
            raise Refusal(400, "RECORDED", "Unknown role.")
        if item == "orchard":
            self.hold(role, action, subject, "The quote is unsigned, so there is nothing to bill.",
                      "Only a signed order can be invoiced.", cite)
        if item == "nishikawa_po":
            self.hold(role, action, subject, "The customer's PO number is not on file. It is never invented.",
                      "A PO-mandated invoice cannot be finalised without its PO.", cite)
        if item == "coastline_golive" and not self.sim["golive_confirmed"]:
            self.hold(role, action, subject, "Ops has not posted written confirmation that the integration is live.",
                      "The go-live invoice is raised on the date Munia confirms go-live in writing.", cite)
        self.guard(role, action, subject, cite)
        spec = self.invoice_spec(item)
        if not spec:
            raise Refusal(400, "RECORDED", "That item is not an invoice.")
        receipt = self.staged.get(item)
        if action == "finalize_invoice":
            return self.finalize(role, item, entry, spec, receipt, confirm)
        if receipt:
            return {"ok": True, "already": True, "receipt": receipt}
        return self.stage(role, item, entry, spec, confirm)

    def invoice_payloads(self, item, spec):
        key = ("stage_invoice", item)
        pending = self.pending.get(key) or {}
        customer = self.store.recall(spec["customer_ref"])
        metadata = dict(TAG, item=item, order_reference=spec["reference"])
        if spec["po"]:
            metadata["po_number"] = spec["po"]
        create = {"request_id": pending.get("create") or new_request_id(),
                  "billing_customer_id": customer["awx_id"] if customer else "(billing customer from step 1)",
                  "currency": spec["currency"], "collection_method": "OUT_OF_BAND", "days_until_due": spec["days"],
                  "memo": spec["memo"], "metadata": metadata}
        lines = {"request_id": pending.get("lines") or new_request_id(), "line_items": [
            {"price": dict({"product_id": (self.store.recall("product:" + line["product"]) or {}).get("awx_id")
                            or f"({line['product']} product from step 1)", "pricing_model": line["model"],
                            "description": line["description"]},
                           **({"flat_amount": plain(line["amount"])} if line["model"] == "FLAT"
                              else {"unit_amount": plain(line["amount"])})),
             "quantity": line["quantity"]} for line in spec["lines"]]}
        self.pending[key] = {"create": create["request_id"], "lines": lines["request_id"]}
        return create, lines, customer

    def stage(self, role, item, entry, spec, confirm):
        create, lines, customer = self.invoice_payloads(item, spec)
        if not confirm:
            dry = self.awx.call(("invoices", "create"), body=create, dry=True)
            return {"ok": True, "preview": {
                "kind": "invoice", "title": f"Draft invoice: {entry['title']}", "total": plain(spec["total"]),
                "currency": spec["currency"],
                "steps": [("Reuse the billing customer and products already in the sandbox" if customer
                           else "Create the billing customer and products"),
                          "Create a draft invoice, collected out of band",
                          f"Add {len(spec['lines'])} line item{'s' if len(spec['lines']) != 1 else ''}",
                          f"Read the draft back and check the total is {money(spec['currency'], spec['total'])}"],
                "checks": [c for c in [
                    f"Purchase order {spec['po']} is on the draft" if spec["po"] else None,
                    f"Currency fixed to the signed order: {spec['currency']}",
                    f"Net {spec['days']} days", spec["tax_note"]] if c],
                "command": "airwallex invoices create --confirm", "payload": create, "lines": lines,
                "dry_run": call_summary(dry), "confirm_label": "Create draft in sandbox", "cite": spec["cite"]}}
        if self.awx.offline:
            return self.finish(role, "stage_invoice", item, entry, {
                "mode": "rehearsal", "state": "Rehearsed, not sent", "status": "REHEARSED", "kind": "invoice",
                "title": entry["title"], "request_id": create["request_id"], "command": "airwallex invoices create --confirm",
                "rows": [{"label": "Total", "value": money(spec["currency"], spec["total"])},
                         {"label": "Sent to Airwallex", "value": "No. Offline rehearsal."}]}, spec["cite"])
        calls = []
        for line in spec["lines"]:
            self.ensure("product:" + line["product"], "product", ("products", "create"), {
                "name": {"platform": "Munia platform subscription", "implementation": "Munia implementation"}[line["product"]],
                "description": "Munia Labs (fictional case data)", "metadata": TAG}, calls)
        customer_id = self.ensure(spec["customer_ref"], "billing_customer", ("billing-customers", "create"),
                                  dict(spec["customer"], metadata=TAG), calls)
        create, lines, _ = self.invoice_payloads(item, spec)
        create["billing_customer_id"] = customer_id
        made = self.send(("invoices", "create"), create, calls)
        invoice_id = made["data"]["id"]
        self.store.remember("invoice:" + item, "invoice", invoice_id, {"item": item, "status": "DRAFT"})
        self.send(("invoices", "line-items", "add"), lines, calls, ids=[invoice_id])
        check = self.awx.call(("invoices", "get"), ids=[invoice_id])
        calls.append(check)
        total = Decimal(str((check.get("data") or {}).get("total_amount", 0))) if check["ok"] else None
        if total != spec["total"]:
            raise Refusal(502, "RECORDED", "The draft was created but its total does not match the order. It was left as a draft.",
                          calls=[call_summary(c) for c in calls])
        self.pending.pop(("stage_invoice", item), None)
        data = check["data"]
        return self.finish(role, "stage_invoice", item, entry, {
            "mode": "live", "state": "Draft in sandbox", "status": data.get("status", "DRAFT"), "kind": "invoice",
            "title": entry["title"], "id": invoice_id, "request_id": create["request_id"],
            "command": "airwallex invoices create --confirm", "ms": sum(c.get("ms", 0) for c in calls),
            "rows": [{"label": "Airwallex invoice", "value": invoice_id},
                     {"label": "Number", "value": data.get("number", "")},
                     {"label": "Status", "value": data.get("status", "DRAFT")},
                     {"label": "Total read back", "value": money(spec["currency"], total)},
                     {"label": "Terms", "value": f"Net {spec['days']} days, out of band"}]
                    + ([{"label": "Purchase order", "value": spec["po"]}] if spec["po"] else []),
            "calls": [call_summary(c) for c in calls]}, spec["cite"])

    def finalize(self, role, item, entry, spec, receipt, confirm):
        if not receipt or receipt.get("mode") != "live":
            raise Refusal(409, "HELD_BY_POLICY", "Stage the draft in the sandbox first.")
        if receipt.get("status") == "FINALIZED":
            return {"ok": True, "already": True, "receipt": receipt}
        invoice_id = receipt["id"]
        if not confirm:
            dry = self.awx.call(("invoices", "finalize"), ids=[invoice_id], dry=True)
            return {"ok": True, "preview": {
                "kind": "finalize", "title": f"Finalise {entry['title']}", "total": plain(spec["total"]),
                "currency": spec["currency"],
                "steps": ["Finalise the draft. Airwallex assigns the invoice number.", "This cannot be undone. A finalised invoice can only be voided."],
                "checks": [c for c in [f"Purchase order {spec['po']} is on the invoice" if spec["po"] else None,
                                       f"Total {money(spec['currency'], spec['total'])}", spec["tax_note"]] if c],
                "command": f"airwallex invoices finalize {invoice_id} --confirm", "payload": None,
                "dry_run": call_summary(dry), "confirm_label": "Finalise in sandbox", "cite": spec["cite"]}}
        calls = []
        done = self.send(("invoices", "finalize"), None, calls, ids=[invoice_id])
        data = done["data"]
        self.store.remember("invoice:" + item, "invoice", invoice_id, {"item": item, "status": data.get("status")})
        return self.finish(role, "finalize_invoice", item, entry, dict(
            receipt, state="Finalised in sandbox", status=data.get("status", "FINALIZED"),
            command=f"airwallex invoices finalize {invoice_id} --confirm", link=data.get("hosted_url"),
            ms=sum(c.get("ms", 0) for c in calls),
            rows=[{"label": "Airwallex invoice", "value": invoice_id},
                  {"label": "Number", "value": data.get("number", "")},
                  {"label": "Status", "value": data.get("status", "")},
                  {"label": "Total", "value": money(spec["currency"], Decimal(str(data.get("total_amount", 0))))},
                  {"label": "Terms", "value": f"Net {spec['days']} days, out of band"}]
                 + ([{"label": "Purchase order", "value": spec["po"]}] if spec["po"] else []),
            calls=[call_summary(c) for c in calls]), spec["cite"])

    # --- cards
    def card_action(self, role, item, confirm, others=()):
        entry = self.item(item)
        key = item.replace("card_", "")
        replay = engine.card_replay(self.pack, self.policy)
        program = replay["programs"].get(key)
        if not program:
            raise Refusal(400, "RECORDED", "That item is not a card.")
        permission = "approve_card" if (program["needs_cfo"] and item not in self.sim["approved_cards"]) else "issue_card"

        def named(card_item):
            card = replay["programs"].get(str(card_item).replace("card_", ""))
            title = self.item(card_item)["title"]
            return f"the {title[0].lower() + title[1:]} ({money(card['currency'], card['cap'])} a month)" if card else None

        subject = named(item)
        self.guard(role, permission, subject, self.pack.card_memo["cite"]["label"],
                   also=[name for name in (named(other) for other in others if other != item) if name])
        if self.staged.get(item):
            return {"ok": True, "already": True, "receipt": self.staged[item]}
        def traveller(index, name):
            ref = slug(name) or f"traveller_{index + 1}"
            return ref, f"munia-sales-{ref.replace('_', '-')}@example.invalid", name

        holders = ([traveller(index, name) for index, name in enumerate(program["cardholders"])]
                   if key == "travel" else [CARDHOLDERS[key] + (program["owner"],)])
        pending = self.pending.setdefault(("card", item), {})
        # Sent on every card: left out, the sandbox adds its own per-transaction limit (engine.SANDBOX_DEFAULT_PER_TRANSACTION),
        # which would decline one large cloud charge whatever the monthly limit says.
        per_transaction = program["per_transaction"] if key == "software" else program["cap"]
        limits = [{"amount": plain(program["cap"]), "interval": "MONTHLY"},
                  {"amount": plain(per_transaction), "interval": "PER_TRANSACTION"}]
        payloads = []
        for ref, _, label in holders:
            known = self.store.recall("cardholder:" + ref)
            payloads.append({
                "request_id": pending.setdefault(ref, new_request_id()),
                "cardholder_id": known["awx_id"] if known else "(cardholder from step 1)",
                "form_factor": "VIRTUAL", "created_by": "Munia CFO", "is_personalized": False,
                "nick_name": (f"Munia sales travel, {label}" if key == "travel" else f"Munia {program['title'].lower()}")[:50],
                "authorization_controls": {"allowed_transaction_count": "MULTIPLE",
                                           "transaction_limits": {"currency": program["currency"], "limits": limits}},
                "program": {"purpose": "COMMERCIAL"}, "metadata": dict(TAG, program=key)})
        breaches = len(program["breaches"])
        unit = "person-months" if key == "travel" else "months"
        warning = (f"Replay of April to September: {breaches} of {program['months']} {unit} "
                   f"{'exceeds' if breaches == 1 else 'exceed'} this limit, by "
                   f"{money(program['currency'], program['declined_total'])} in total. Issued as is, charges over the limit decline."
                   if breaches else f"Replay of April to September: no {unit} exceed this limit.")
        if not confirm:
            dry = self.awx.call(("cards", "create"), body=payloads[0], dry=True, account=True)
            return {"ok": True, "preview": {
                "kind": "card", "title": f"Issue {entry['title'][0].lower() + entry['title'][1:]}",
                "total": plain(program["cap"]), "currency": program["currency"], "per": "a month",
                "steps": [f"Reuse or create {len(holders)} cardholder{'s' if len(holders) != 1 else ''}",
                          f"Create {len(holders)} virtual card{'s' if len(holders) != 1 else ''} with the monthly limit "
                          f"and a per-transaction limit of {money(program['currency'], per_transaction)}"],
                "checks": [warning] + ([] if key == "software" else [
                    "The per-transaction limit is set to the monthly limit. Left out, the sandbox adds one of "
                    f"{engine.SANDBOX_DEFAULT_PER_TRANSACTION:,.0f}, which would decline a single large charge."])
                + ["Card numbers, security codes and expiry are never shown here."],
                "warning": warning if breaches else "", "replay": self.block_replay(key, program) if key != "travel" else None,
                "command": "airwallex cards create --confirm", "payload": payloads[0], "count": len(payloads),
                "dry_run": call_summary(dry), "confirm_label": "Issue in sandbox", "cite": self.pack.card_memo["cite"]}}
        if permission == "approve_card":
            sim = self.sim
            sim["approved_cards"] = sorted(set(sim["approved_cards"]) | {item})
            self.store.put("sim", sim)
        if self.awx.offline:
            return self.finish(role, permission, item, entry, {
                "mode": "rehearsal", "state": "Rehearsed, not sent", "status": "REHEARSED", "kind": "card",
                "title": entry["title"], "request_id": payloads[0]["request_id"], "command": "airwallex cards create --confirm",
                "rows": [{"label": "Monthly limit", "value": money(program["currency"], program["cap"])},
                         {"label": "Sent to Airwallex", "value": "No. Offline rehearsal."}], "warning": warning if breaches else ""},
                self.pack.card_memo["cite"])
        calls, cards = [], []
        for (ref, email, label), payload in zip(holders, payloads):
            issued = self.store.recall(f"card:{item}:{ref}")
            if issued and issued.get("epoch") == self.store.epoch:
                # A retry after a partial failure must not issue the same person a second card.
                cards.append({"id": issued["awx_id"], "status": (issued.get("data") or {}).get("status"), "label": label,
                              "request_id": payload["request_id"]})
                continue
            payload["cardholder_id"] = self.ensure_cardholder(ref, email, calls)
            made = self.send(("cards", "create"), payload, calls, account=True)
            card_id = made["data"].get("card_id")
            self.store.remember(f"card:{item}:{ref}", "card", card_id, {"item": item, "status": made["data"].get("card_status")})
            cards.append({"id": card_id, "status": made["data"].get("card_status"), "label": label,
                          "request_id": payload["request_id"]})
        self.pending.pop(("card", item), None)
        rows = [{"label": "Airwallex card" if len(cards) == 1 else f"Card, {card['label']}", "value": card["id"]} for card in cards]
        rows += [{"label": "Status", "value": cards[0]["status"] or ""},
                 {"label": "Monthly limit", "value": money(program["currency"], program["cap"]) + (" each" if len(cards) > 1 else "")},
                 {"label": "Per transaction", "value": money(program["currency"], per_transaction)}]
        return self.finish(role, permission, item, entry, {
            "mode": "live", "state": "Issued in sandbox", "status": cards[0]["status"], "kind": "card",
            "title": entry["title"], "id": cards[0]["id"], "request_id": cards[0]["request_id"],
            "command": "airwallex cards create --confirm", "ms": sum(c.get("ms", 0) for c in calls), "rows": rows,
            "warning": warning if breaches else "", "calls": [call_summary(c) for c in calls]}, self.pack.card_memo["cite"])

    def ensure_cardholder(self, ref, email, calls):
        known = self.store.recall("cardholder:" + ref)
        if known:
            return known["awx_id"]
        listed = self.awx.call(("cardholders", "list"), account=True)
        calls.append(listed)
        for holder in ((listed.get("data") or {}).get("items") or []) if listed["ok"] else []:
            if holder.get("email") == email:
                self.store.remember("cardholder:" + ref, "cardholder", holder["cardholder_id"], {"email": email})
                return holder["cardholder_id"]
        made = self.send(("cardholders", "create"), {"request_id": new_request_id(), "email": email, "type": "DELEGATE"},
                         calls, account=True)
        self.store.remember("cardholder:" + ref, "cardholder", made["data"]["cardholder_id"], {"email": email})
        return made["data"]["cardholder_id"]

    # --- beneficiaries
    def validate_beneficiaries(self, role):
        self.guard(role, "validate_beneficiaries", "the payee check")
        checker = self.addons.get("_beneficiary_check")
        if not checker:
            raise Refusal(501, "RECORDED", "The payee check is not part of this build.")
        return checker(self, role)

    # --- shared plumbing
    def ensure(self, ref, kind, words, body, calls, account=False):
        known = self.store.recall(ref)
        if known:
            return known["awx_id"]
        made = self.send(words, dict(body, request_id=new_request_id()), calls, account=account)
        self.store.remember(ref, kind, made["data"]["id"], {"name": body.get("name")})
        return made["data"]["id"]

    def send(self, words, body, calls, ids=(), account=False):
        result = self.awx.call(words, ids=ids, body=body, confirm=True, account=account)
        calls.append(result)
        if not result["ok"]:
            raise Refusal(502, "RECORDED", f"Airwallex did not accept `{' '.join(words)}`: {result.get('error')}",
                          calls=[call_summary(c) for c in calls])
        return result

    def finish(self, role, action, item, entry, receipt, cite):
        receipt = dict(plain(receipt), item=item, action=action, by=role, at=receipt.get("at") or now())
        audit_id = self.store.audit(
            role, action, "APPROVED", subject=entry["title"], rule_cited=RULES.get(action, ("", ""))[0],
            source_citation=(cite or {}).get("label", ""), request_id=receipt.get("request_id", ""),
            airwallex_receipt_id=receipt.get("id", ""),
            detail=receipt["state"] + (". Offline rehearsal, nothing sent." if receipt["mode"] == "rehearsal" else ""))
        receipt["audit_id"] = audit_id
        staged = self.staged
        staged[item] = receipt
        self.store.put("staged", staged)
        self._sandbox = None  # the Sandbox tab reads the new record back the next time it opens
        title = entry["title"]
        line = {"stage_invoice": f"{handle(role)} staged a draft invoice: {title}.",
                "finalize_invoice": f"{handle(role)} finalised the invoice: {title}.",
                "approve_card": f"{handle(role)} approved and issued the {title[0].lower() + title[1:]}.",
                "issue_card": f"{handle(role)} issued the {title[0].lower() + title[1:]}."}.get(action, f"{handle(role)} completed {title}.")
        if receipt["mode"] == "rehearsal":
            line += " Offline rehearsal: nothing was sent to Airwallex."
        self.say(AGENT, line,
                 [{"type": "receipt", "receipt": receipt}],
                 trace={"intent": action, "sources": [(cite or {}).get("label", "")], "calls": len(receipt.get("calls", []))})
        self.changed()
        return {"ok": True, "receipt": receipt}

    # --- sandbox tab
    def sandbox(self, refresh=False):
        if refresh or self._sandbox is None:
            self._sandbox = self.awx.snapshot()
            self.changed("sandbox")
        side_apps = self.addons.get("_side_apps")
        return plain({"status": self.awx.status(), "reads": self._sandbox, "calls": self.store.calls(),
                      "objects": self.store.objects(), "side_apps": side_apps(self) if side_apps else []})

    def addon_status(self):
        return {name: probe(self) for name, probe in self.addons.items() if name.startswith("status:")}

    # --- reset
    def reset(self, role="presenter"):
        """New run: policy, staged inputs and receipts clear; the audit log keeps everything."""
        stale = [o for o in self.store.objects()
                 if o["kind"] in ("invoice", "card") and o["awx_id"] not in self._cleaning]
        epoch = self.store.reset(role if role in engine.ROLES else "presenter")
        self.pending.clear()
        self._view = None
        self.seed()
        self.changed("reset")
        if stale and not self.awx.offline:
            self._cleaning.update(o["awx_id"] for o in stale)  # a second reset must not tidy these again
            threading.Thread(target=self.cleanup, args=(stale,), daemon=True).start()
        return {"ok": True, "epoch": epoch}

    def cleanup(self, objects):
        """Tidy what the last run created: delete drafts, void finalised invoices, close cards."""
        for obj in objects:
            if obj["kind"] == "invoice":
                # Airwallex deletes a draft and refuses to delete an issued invoice, so that one is voided.
                verb = "delete" if obj["data"].get("status") == "DRAFT" else "void"
                done = self.awx.call(("invoices", verb), ids=[obj["awx_id"]], confirm=True)
            else:
                done = self.awx.call(("cards", "update"), ids=[obj["awx_id"]], body={"card_status": "CLOSED"},
                                     confirm=True, account=True)
            if done["ok"]:
                self.store.forget(obj["ref"], obj["awx_id"])  # a new run may already hold this ref
            self._cleaning.discard(obj["awx_id"])
        self._sandbox = None
        self.changed("sandbox")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def find_item(items, identifier):
    return next((entry for entry in items if entry["id"] == identifier), None)


def call_summary(result):
    """What the UI shows for one CLI call: command, mode, time, and the JSON that came back."""
    return {"command": result.get("command"), "mode": result.get("mode"), "ok": result.get("ok"),
            "ms": result.get("ms"), "request_id": result.get("request_id"), "at": result.get("at"),
            "data": result.get("data"), "error": result.get("error"), "cached_at": result.get("cached_at")}
