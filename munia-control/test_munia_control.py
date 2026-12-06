"""Checks for the Munia Finance Control Center.

The engine tests read the real data pack (kept out of Git under materials/) and are
skipped when it is absent. Nothing here calls Docker or Airwallex: the CLI adapter is
given a fake runner.
"""
from datetime import date
from decimal import Decimal
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import datapack  # noqa: E402
import engine  # noqa: E402

pack_present = pytest.mark.skipif(not (datapack.PACK_DIR / datapack.EXTRACT).exists(),
                                  reason="data pack is not in this checkout")


@pytest.fixture(scope="module")
def pack():
    return datapack.load()


@pytest.fixture()
def policy(pack):
    return engine.default_policy(pack)


@pytest.fixture()
def sim():
    return engine.default_sim()


def find(items, identifier):
    return next(entry for entry in items if entry["id"] == identifier)


# ------------------------------------------------------------ the one clock

@pack_present
def test_clock_is_the_extract_date(pack):
    assert pack.as_of == date(2026, 9, 30)
    assert pack.running_balances_included is False


def test_engine_never_reads_the_wall_clock():
    source = (HERE / "engine.py").read_text(encoding="utf-8")
    assert "today()" not in source and "now()" not in source


# ---------------------------------------------------------------- finding 1

@pack_present
def test_orchard_quote_is_blocked_from_billing(pack, policy, sim):
    orchard = engine.orchard_view(pack)
    assert orchard["signed"] is False and orchard["blank_signatures"] == 2
    assert orchard["status_line"] == "QUOTE ONLY. NOT ACCEPTED"
    assert orchard["annual"] == Decimal(96000)
    _, items = engine.build_findings(pack, policy, sim)
    entry = find(items, "orchard")
    assert entry["lane"] == "blocked" and entry["action"] is None


# ---------------------------------------------------------------- finding 2

@pack_present
def test_coastline_dates(pack, sim):
    view = engine.coastline_view(pack, sim)
    assert view["milestone"] == Decimal(190000)
    assert view["target"]["confirmed"] == date(2026, 11, 30)
    assert view["target"]["due"] == date(2026, 12, 14)
    assert view["slip"]["confirmed"] == date(2026, 12, 21)
    assert view["slip"]["due"] == date(2027, 1, 4)
    assert view["latest_for_december"] == date(2026, 12, 17)
    assert view["deposit"] == Decimal(10000) and view["deposit_due"] == date(2026, 10, 13)
    assert view["deposit_invoiced"] is False


@pack_present
def test_coastline_invoice_is_held_until_ops_confirms(pack, policy, sim):
    _, items = engine.build_findings(pack, policy, sim)
    held = find(items, "coastline_golive")
    assert held["lane"] == "held" and held["action"]["key"] == "confirm_golive"
    assert find(items, "coastline_deposit")["lane"] == "ready"

    sim.update(golive_confirmed=True, golive_date="2026-12-21")
    findings, items = engine.build_findings(pack, policy, sim)
    released = find(items, "coastline_golive")
    assert released["lane"] == "ready" and released["action"]["key"] == "stage_invoice"
    scenario = next(f for f in findings if f["id"] == "T2")["scenarios"]["confirmed"]
    assert scenario["due"] == date(2027, 1, 4) and scenario["month"] == "2027-01"


@pack_present
def test_december_only_counts_coastline_once_confirmed_in_time(pack, policy, sim):
    before = engine.forward_view(pack, policy, sim)["december_aud"]
    assert before["held"] == Decimal(190000)
    sim.update(golive_confirmed=True, golive_date="2026-11-30")
    after = engine.forward_view(pack, policy, sim)["december_aud"]
    assert after["held"] == 0 and after["firm"] == before["firm"] + Decimal(190000)
    sim.update(golive_date="2026-12-21")
    slipped = engine.forward_view(pack, policy, sim)["december_aud"]
    assert slipped["held"] == 0 and slipped["firm"] == before["firm"]


# ---------------------------------------------------------------- finding 3

@pack_present
def test_hoshino_schedule_and_overage(pack):
    view = engine.hoshino_view(pack, 130000)
    assert [q["base"] for q in view["quarters"]] == [Decimal(7200000), Decimal(9000000), Decimal(10800000), Decimal(10800000)]
    assert view["q1"]["issue"] == date(2026, 11, 1) and view["q1"]["due"] == date(2026, 12, 1)
    assert view["po"] == "HRG-PO-88213"
    assert view["overage"] == Decimal(1200000)
    assert engine.hoshino_view(pack, 145000)["overage"] == Decimal(1800000)
    assert engine.hoshino_view(pack, 100000)["overage"] == 0
    assert engine.hoshino_view(pack, 80000)["overage"] == 0


@pack_present
def test_missing_po_holds_the_nishikawa_invoice(pack, policy, sim):
    _, items = engine.build_findings(pack, policy, sim)
    entry = find(items, "nishikawa_po")
    assert entry["lane"] == "held" and entry["action"] is None
    assert entry["amount"] == {"currency": "JPY", "value": Decimal(6000000)}
    assert entry["cite"]["row"] == 31


# ---------------------------------------------------------------- finding 4

@pack_present
def test_duplicate_and_bank_change_are_detected(pack, sim):
    controls = engine.supplier_controls(pack, sim)
    duplicate = controls["duplicates"][0]
    assert duplicate["payee"] == "ML contractor B" and duplicate["rows"] == [25, 29]
    assert duplicate["amount"] == Decimal(55000000)
    change = controls["bank_changes"][0]
    assert change["payee"] == "ML contractor D" and change["paid_since"] == Decimal(84000000)
    assert engine.duplicate_check(controls, "ML contractor B", controls["run_month"])["blocked"] is True
    assert engine.duplicate_check(controls, "ML contractor B", "2026-11")["blocked"] is False


@pack_present
def test_supplier_run_rolls_weekends_and_flags_the_rail_limit(pack, sim):
    controls = engine.supplier_controls(pack, sim)
    studio = controls["lines"][0]
    assert studio["due"] == date(2026, 10, 26)  # the 25th is a Sunday
    assert [flag["key"] for flag in studio["flags"]] == ["rail"]
    assert controls["total"] == Decimal(860000000)
    held = next(line for line in controls["lines"] if line["payee"] == "ML contractor D")
    assert held["state"] == "held"
    sim["verified_payees"] = ["ML contractor D"]
    released = engine.supplier_controls(pack, sim)
    assert all(line["state"] == "human" for line in released["lines"])


@pack_present
def test_payouts_never_leave_the_human_lane(pack, policy, sim):
    _, items = engine.build_findings(pack, policy, sim)
    assert find(items, "supplier_run")["lane"] == "human"
    assert find(items, "fx_conversion")["lane"] == "human"
    for role in engine.ROLES:
        assert not engine.can(role, "execute_payout")
        assert not engine.can(role, "execute_fx")


# ---------------------------------------------------------------- finding 5

@pack_present
def test_card_replay_against_the_memo(pack, policy):
    replay = engine.card_replay(pack, policy)["programs"]
    cloud = {s["month"]: s for s in replay["cloud"]["series"]}
    assert cloud["2026-08"]["total"] == Decimal("26400.00") and cloud["2026-08"]["over"] == Decimal("1400.00")
    assert len(replay["cloud"]["breaches"]) == 1 and replay["cloud"]["needs_cfo"]
    ads = {s["month"]: s for s in replay["ads"]["series"]}
    assert ads["2026-08"]["total"] == Decimal("8400.00") and replay["ads"]["needs_cfo"]
    assert [t["row"] for t in replay["software"]["over_per_transaction"]] == [55, 77, 115, 143]
    assert len(replay["software"]["breaches"]) == 5 and not replay["software"]["needs_cfo"]
    assert len(replay["travel"]["breaches"]) == 6 and replay["travel"]["months"] == 19


@pack_present
def test_policy_edits_change_the_outcome(pack, policy, sim):
    wider, changed = engine.clean_policy({"cap_cloud": 30000, "cap_ads": 9000}, policy)
    assert changed == ["cap_cloud", "cap_ads"]
    replay = engine.card_replay(pack, wider)["programs"]
    assert replay["cloud"]["breaches"] == [] and replay["ads"]["breaches"] == []

    _, items = engine.build_findings(pack, policy, sim)
    assert find(items, "card_cloud")["action"]["key"] == "approve_card"
    relaxed, _ = engine.clean_policy({"card_approval_threshold_usd": 30000}, policy)
    _, items = engine.build_findings(pack, relaxed, sim)
    assert find(items, "card_cloud")["action"]["key"] == "issue_card"

    with pytest.raises(ValueError):
        engine.clean_policy({"cap_cloud": -5}, policy)
    with pytest.raises(ValueError):
        engine.clean_policy({"made_up": 1}, policy)
    with pytest.raises(ValueError):
        engine.clean_policy({"cap_cloud": True}, policy)


# ---------------------------------------------------------------- finding 6

@pack_present
def test_budget_unit_error(pack):
    budget = engine.budget_check(pack)
    assert [flag["cite"]["row"] for flag in budget["flagged"]] == [5, 6]
    assert budget["stated_total"] == Decimal(14015000)
    assert budget["stated_flagged"] == Decimal(10320000)
    assert budget["overstated"].quantize(Decimal("0.01")) == Decimal("9917556.22")
    assert budget["headcount"] == 52


@pack_present
def test_invoice_integrity_checks(pack, policy):
    checks = engine.invoice_checks(pack)
    assert checks["gaps"] == ["INV-2026-0118"]
    mismatch = checks["mismatches"][0]
    assert mismatch["invoice"] == "INV-2026-0141" and mismatch["billed_currency"] == "SGD"
    assert mismatch["contract_currency"] == "AUD" and mismatch["equivalent"] == Decimal("6737.94")
    commission = engine.partner_commission(pack, policy)
    assert commission["paid"][0]["paid"] == Decimal(24840)
    assert commission["paid"][0]["on_collected"] == Decimal("24829.60")
    assert commission["next"]["amount"] == Decimal("4992.80") and commission["next"]["due_by"] == date(2026, 10, 30)


@pack_present
def test_bank_path_cost(pack):
    cost = engine.bank_path_cost(pack)
    assert len(cost["conversions"]) == 33 and cost["spread_sgd"] == Decimal("6498.27")
    assert [a["row"] for a in cost["anomalies"]] == [162] and cost["anomalies"][0]["short_sgd"] == Decimal("72.96")
    assert cost["lifting"]["JPY"]["amount"] == Decimal(76000) and cost["lifting"]["AUD"]["amount"] == Decimal(220)
    assert cost["wise_fees"] == Decimal("1374.54") and cost["vnd_paid"] == Decimal(5160000000)
    assert cost["total_usd"] == sum(line["usd"] for line in cost["lines"])


# ---------------------------------------------------------------- finding 7

@pack_present
def test_no_balance_is_ever_stated(pack, policy, sim):
    flows = engine.forward_view(pack, policy, sim)
    assert "balance" not in json.dumps(flows, default=str).lower()
    findings, _ = engine.build_findings(pack, policy, sim)
    seventh = next(f for f in findings if f["id"] == "T7")
    assert "Running balances are not included" in seventh["evidence"][0]["text"]


@pack_present
def test_seven_findings_each_with_both_reads_and_evidence(pack, policy, sim):
    findings, items = engine.build_findings(pack, policy, sim)
    assert [f["id"] for f in findings] == ["T1", "T2", "T3", "T4", "T5", "T6", "T7"]
    for finding in findings:
        assert finding["ceo"] and finding["cfo"] and finding["evidence"]
        assert all(evidence["cite"]["label"] for evidence in finding["evidence"])
    known = {entry["id"] for entry in items}
    assert all(set(f["items"]) <= known for f in findings)
    text = json.dumps(findings, default=str) + json.dumps(items, default=str)
    assert "—" not in text  # no em dashes in product copy


# ------------------------------------------------------ roles and hard gates

def test_role_matrix():
    assert engine.can("cfo", "approve_card") and not engine.can("ceo", "approve_card")
    assert not engine.can("cto", "approve_card") and not engine.can("priya", "approve_card")
    assert engine.can("ops", "confirm_golive") and not engine.can("cfo", "confirm_golive")
    assert engine.can("cfo", "edit_policy") and not engine.can("ops", "edit_policy")
    assert all(engine.can(role, "ask") for role in engine.ROLES)


def test_hard_gate_wording_is_exact():
    assert engine.HARD_GATE["payout"] == (
        "I can't execute wire transfers through this tool — that needs to be done in the Airwallex Dashboard.")
    assert engine.HARD_GATE["fx"] == (
        "I can't execute FX conversions through this tool — that needs to be done in the Airwallex Dashboard.")
    assert engine.HARD_GATE["rate_lock"].startswith(
        "Rate locking isn't available — not through this tool and not on the Airwallex Dashboard.")
    assert engine.HARD_GATE["rate_lock"].endswith("but there's no way to reserve or guarantee a rate.")


# ------------------------------------------- the control center, with a fake CLI

import sqlite3  # noqa: E402
import threading  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import addons  # noqa: E402
import agent  # noqa: E402
import awx  # noqa: E402
from control import Control  # noqa: E402
from store import Store  # noqa: E402

CARD_NUMBER = "4111111111111111"


class FakeCLI:
    """Stands in for the Airwallex CLI: answers like the sandbox and keeps what it was sent."""

    def __init__(self, fail_card=0):
        self.sent, self.invoices, self.holders, self.count, self.fail_card = [], {}, [], 0, fail_card

    def new(self, prefix):
        self.count += 1
        return f"{prefix}_{self.count}"

    def confirmed(self, words):
        return [(text, data) for text, data in self.sent if words in text and "--confirm" in text]

    def __call__(self, argv, body, timeout):
        text = " ".join(argv)
        data = json.loads(body.decode("utf-8")) if body else None
        self.sent.append((text, data))

        def ok(payload):
            return 0, json.dumps(payload), ""

        def refused(message, source):
            return 1, "", json.dumps({"api_response": {"http_status": 400, "body": {
                "code": "validation_error", "message": message, "source": source}}})

        if "--dry-run" in argv:
            return ok({"dry_run": True})
        if "products create" in text:
            return ok({"id": self.new("prd")})
        if "billing-customers create" in text:
            return ok({"id": self.new("bcus")})
        if "invoices create" in text:
            invoice = self.new("inv")
            self.invoices[invoice] = {"status": "DRAFT", "total": Decimal(0)}
            return ok({"id": invoice, "status": "DRAFT"})
        if "invoices line-items add" in text:
            invoice = argv[argv.index("add") + 1]
            self.invoices[invoice]["total"] = sum(
                Decimal(str(line["price"].get("flat_amount") or line["price"]["unit_amount"])) * line["quantity"]
                for line in data["line_items"])
            return ok({})
        if "invoices get" in text or "invoices finalize" in text:
            invoice = argv[argv.index("get" if "invoices get" in text else "finalize") + 1]
            if "finalize" in text:
                self.invoices[invoice]["status"] = "FINALIZED"
            entry = self.invoices[invoice]
            return ok({"id": invoice, "status": entry["status"], "total_amount": float(entry["total"]),
                       "number": "INV-TEST-0001" if entry["status"] == "FINALIZED" else "INV-TEST-DRAFT",
                       "hosted_url": "https://example.invalid/invoice"})
        if "cardholders list" in text:
            return ok({"items": self.holders})
        if "cardholders create" in text:
            if " " in data["email"]:
                return refused("Must be a valid email address.", "email")
            holder = {"cardholder_id": self.new("holder"), "email": data["email"]}
            self.holders.append(holder)
            return ok(holder)
        if "cards create" in text:
            if self.fail_card and len(self.confirmed("cards create")) == self.fail_card:
                self.fail_card = 0
                return refused("Card issuing is briefly unavailable.", "")
            return ok({"card_id": self.new("card"), "card_status": "ACTIVE", "card_number": CARD_NUMBER, "cvv": "123"})
        if "cards update" in text:
            return ok({"card_status": data["card_status"]})
        if "conversion-rates get-current" in text:
            return ok({"rate": 26000.5})
        if "beneficiary-schemas generate" in text:
            return ok({"fields": [{"key": key, "required": key != "nickname"}
                                  for key in ("entity_type", "company_name", "swift_code", "account_number", "nickname")]})
        return ok({"items": []})


@pytest.fixture()
def cli():
    return FakeCLI()


@pytest.fixture()
def control(pack, cli, tmp_path):
    return addons.install(Control(tmp_path, runner=cli, pack=pack))


def last_audit(control):
    return control.store.audit_rows(1)[0]


def last_message(control):
    return control.store.messages()[-1]


@pack_present
def test_ceo_is_blocked_on_the_server_and_the_cfo_is_tagged(control, cli):
    status, body = control.act("ceo", "approve_card", "card_cloud", confirm=True)
    assert status == 403 and body["decision"] == "BLOCKED_403" and body["needs"] == ["cfo"]
    row = last_audit(control)
    assert (row["actor_role"], row["action"], row["decision"]) == ("ceo", "approve_card", "BLOCKED_403")
    message = last_message(control)
    assert message["role"] == "agent" and "@CFO" in message["body"]["text"]
    assert message["body"]["blocks"][0]["type"] == "denied"
    assert cli.sent == []  # refused before anything reached Airwallex


@pack_present
def test_policy_holds_apply_to_every_role(control, cli):
    for role in ("ceo", "cfo", "ops"):
        for item in ("orchard", "nishikawa_po", "coastline_golive"):
            status, body = control.act(role, "stage_invoice", item, confirm=True)
            assert status == 409 and body["decision"] == "HELD_BY_POLICY"
            assert last_audit(control)["decision"] == "HELD_BY_POLICY"
    assert cli.sent == []


@pack_present
def test_money_movement_is_refused_for_every_role(control, cli):
    for role in engine.ROLES:
        for action, kind in (("request_payout", "payout"), ("request_fx", "fx"), ("request_rate_lock", "rate_lock")):
            status, body = control.act(role, action)
            assert status == 403 and body["decision"] == "HARD_GATE_REFUSAL"
            assert body["message"] == engine.HARD_GATE[kind]
            assert last_audit(control)["decision"] == "HARD_GATE_REFUSAL"
    assert not [text for text, _ in cli.sent if "--confirm" in text]
    for words in (("transfers", "create"), ("conversions", "create"), ("beneficiaries", "create"), ("auth", "login")):
        with pytest.raises(PermissionError):
            control.awx.call(words, confirm=True)


@pack_present
def test_golive_then_stage_then_finalise(control, cli):
    assert control.act("cfo", "confirm_golive", params={"date": "2026-11-30"}, confirm=True)[0] == 403
    status, body = control.act("ops", "confirm_golive", params={"date": "2026-11-30"})
    assert status == 200 and body["preview"]["kind"] == "golive" and not control.sim["golive_confirmed"]
    assert control.act("ops", "confirm_golive", params={"date": "2026-11-30"}, confirm=True)[0] == 200
    assert control.sim["golive_confirmed"]

    status, body = control.act("cfo", "stage_invoice", "coastline_golive")
    assert status == 200 and body["preview"]["dry_run"]["mode"] == "dry-run"
    assert not cli.confirmed("invoices create")  # a preview creates nothing
    status, body = control.act("cfo", "stage_invoice", "coastline_golive", confirm=True)
    receipt = body["receipt"]
    assert status == 200 and receipt["mode"] == "live" and receipt["status"] == "DRAFT" and receipt["id"].startswith("inv_")
    create = cli.confirmed("invoices create")[0][1]
    assert create["currency"] == "AUD" and create["days_until_due"] == 14 and create["request_id"] == receipt["request_id"]
    row = last_audit(control)
    assert row["decision"] == "APPROVED" and row["airwallex_receipt_id"] == receipt["id"] and row["request_id"]

    assert control.act("ops", "finalize_invoice", "coastline_golive", confirm=True)[0] == 403
    status, body = control.act("cfo", "finalize_invoice", "coastline_golive", confirm=True)
    assert status == 200 and body["receipt"]["status"] == "FINALIZED"


@pack_present
def test_hoshino_draft_carries_the_po_number(control, cli):
    control.act("cfo", "stage_invoice", "hoshino_q1", confirm=True)
    create = cli.confirmed("invoices create")[0][1]
    assert create["metadata"]["po_number"] == "HRG-PO-88213" and "HRG-PO-88213" in create["memo"]
    assert create["currency"] == "JPY"


@pack_present
def test_a_retry_never_issues_a_second_card(pack, tmp_path):
    cli = FakeCLI(fail_card=2)
    control = Control(tmp_path, runner=cli, pack=pack)
    status, _ = control.act("ops", "issue_card", "card_travel", confirm=True)
    assert status == 502
    status, body = control.act("ops", "issue_card", "card_travel", confirm=True)
    assert status == 200 and body["receipt"]["mode"] == "live"
    emails = [holder["email"] for holder in cli.holders]
    assert len(emails) == 6 and len(set(emails)) == 6 and not any(" " in email for email in emails)
    issued = [data["cardholder_id"] for text, data in cli.confirmed("cards create")]
    assert len(issued) == 7 and len(set(issued)) == 6  # one refused attempt, then exactly one card per traveller


@pack_present
def test_card_numbers_never_leave_the_adapter(control, cli):
    status, body = control.act("ops", "issue_card", "card_software", confirm=True)
    assert status == 200
    everything = json.dumps([control.state(), control.store.calls(), body], default=str)
    assert CARD_NUMBER not in everything
    response = next(call for call in control.store.calls() if "cards create" in call["command"])["response"]
    assert response["card_number"] == awx.WITHHELD and response["cvv"] == awx.WITHHELD


@pack_present
def test_offline_rehearsal_sends_nothing_and_invents_no_id(pack, cli, tmp_path):
    control = Control(tmp_path, runner=cli, pack=pack, offline=True)
    status, body = control.act("cfo", "stage_invoice", "hoshino_q1", confirm=True)
    receipt = body["receipt"]
    assert status == 200 and receipt["mode"] == "rehearsal" and "id" not in receipt
    assert "request_id" not in receipt and last_audit(control)["request_id"] == ""  # no request reached Airwallex
    assert "nothing was sent" in last_message(control)["body"]["text"].lower()
    assert cli.sent == []


def test_a_login_file_race_is_retried_once(tmp_path, monkeypatch):
    monkeypatch.setattr(awx.time, "sleep", lambda _: None)
    answers = [(1, "", "Error: no valid credentials found"), (0, "{}", "")]
    calls = []

    def flaky(argv, body, timeout):
        calls.append(argv)
        return answers[len(calls) - 1]

    result = awx.Airwallex(tmp_path / "snapshot.json", runner=flaky).call(("auth", "whoami"))
    assert result["ok"] and len(calls) == 2


@pack_present
def test_audit_log_is_append_only_and_survives_a_reset(control):
    control.act("ceo", "approve_card", "card_cloud")
    control.act("ops", "confirm_golive", params={"date": "2026-11-30"}, confirm=True)
    before = control.store.audit_count()
    with pytest.raises(sqlite3.DatabaseError):
        control.store.db.execute("UPDATE audit SET decision = 'APPROVED'")
    with pytest.raises(sqlite3.DatabaseError):
        control.store.db.execute("DELETE FROM audit")
    control.reset("cfo")
    assert control.store.audit_count() == before + 1 and last_audit(control)["action"] == "reset_demo_state"
    assert not control.sim["golive_confirmed"] and len(control.store.messages()) == 5


@pack_present
def test_reset_cleans_up_what_the_run_created(control, cli):
    control.act("ops", "issue_card", "card_software", confirm=True)
    control.act("cfo", "stage_invoice", "hoshino_q1", confirm=True)
    made = [entry for entry in control.store.objects() if entry["kind"] in ("invoice", "card")]
    assert len(made) == 2
    control.cleanup(made)
    assert cli.confirmed("invoices delete") and cli.confirmed("cards update")[0][1] == {"card_status": "CLOSED"}
    assert not [entry for entry in control.store.objects() if entry["kind"] in ("invoice", "card")]

    control.act("cfo", "stage_invoice", "hoshino_q1", confirm=True)
    control.act("cfo", "finalize_invoice", "hoshino_q1", confirm=True)
    control.cleanup([entry for entry in control.store.objects() if entry["kind"] == "invoice"])
    assert len(cli.confirmed("invoices delete")) == 1 and len(cli.confirmed("invoices void")) == 1  # an issued invoice is voided


@pack_present
def test_a_second_reset_does_not_repeat_the_clean_up(control, cli, monkeypatch):
    control.act("cfo", "stage_invoice", "hoshino_q1", confirm=True)
    passes = []
    monkeypatch.setattr(threading, "Thread",
                        lambda target, args, daemon: SimpleNamespace(start=lambda: passes.append((target, args))))
    control.reset()
    control.reset()  # pressed again while the first clean-up is still running
    assert len(passes) == 1
    target, args = passes[0]
    target(*args)
    assert len(cli.confirmed("invoices delete")) == 1 and not control._cleaning


@pack_present
def test_every_prompt_chip_is_understood(control):
    for chip in agent.CHIPS:
        assert agent.route(control, "ceo", chip["text"]).intent != "fallback", chip["label"]
    assert agent.route(control, "ceo", "What is the weather in Tokyo?").intent == "fallback"


@pack_present
def test_payee_check_reads_the_schema_and_creates_nothing(control, cli):
    assert control.act("ceo", "validate_beneficiaries", "supplier_run")[0] == 403
    status, body = control.act("ops", "validate_beneficiaries", "supplier_run")
    rows = body["result"]["rows"]
    assert status == 200 and [row[1] for row in rows] == ["Company", "Individuals"]
    assert rows[0][2] == "SWIFT code, account number"  # only what the data pack does not already hold
    assert "ML contractor D" in body["result"]["strip"]["label"]
    assert len(cli.sent) == 2 and all("beneficiary-schemas generate" in text and "--confirm" in text for text, _ in cli.sent)
    assert last_audit(control)["decision"] == "RECORDED"


@pack_present
def test_decision_brief_advises_and_changes_nothing(control, cli):
    recorded = json.loads(addons.BRIEF.read_text(encoding="utf-8"))
    assert len(recorded["lenses"]) == 5
    for lens in recorded["lenses"]:
        assert lens["backs"] in addons.BACKS
        assert not any(character.isdigit() for character in lens["why"])  # figures come from the engine, not the recording
    status, body = control.act("ceo", "decision_brief")
    result = body["result"]
    assert status == 200 and len(result["rows"]) == 5
    assert "17 Dec 2026" in result["strip"]["text"] and "AUD 13,500" in result["strip"]["text"]
    assert last_audit(control)["decision"] == "RECORDED"
    assert find(control.view()["items"], "coastline_golive")["lane"] == "held"
    assert cli.sent == []
    control.act("ops", "confirm_golive", params={"date": "2026-12-21"}, confirm=True)
    settled = control.act("cfo", "decision_brief")[1]["result"]["strip"]
    assert settled["label"].startswith("Settled") and "outside December" in settled["text"]


@pack_present
def test_every_card_carries_its_per_transaction_limit(control, cli):
    """Left out, the sandbox adds its own limit of 10,000, which would decline one AWS charge."""
    assert control.act("cfo", "approve_card", "card_cloud", confirm=True)[0] == 200
    assert control.act("ops", "issue_card", "card_software", confirm=True)[0] == 200
    sent = {data["metadata"]["program"]: data["authorization_controls"]["transaction_limits"]["limits"]
            for _, data in cli.confirmed("cards create")}
    limit = lambda key, interval: next(entry["amount"] for entry in sent[key] if entry["interval"] == interval)
    assert limit("cloud", "PER_TRANSACTION") == limit("cloud", "MONTHLY") == 25000
    assert limit("cloud", "PER_TRANSACTION") > engine.SANDBOX_DEFAULT_PER_TRANSACTION
    assert limit("software", "PER_TRANSACTION") == 500 and limit("software", "MONTHLY") == 3000
    assert engine.card_replay(control.pack, control.policy)["programs"]["cloud"]["largest"]["amount"] == Decimal("23100.00")


@pack_present
def test_a_question_about_go_live_never_records_it(control):
    for text in ("Is Coastline go-live confirmed?", "has coastline confirmed go-live", "What if go-live is confirmed on 21 Dec?",
                 "Coastline go-live is not confirmed yet", "Coastline hasn't confirmed go-live"):
        agent.post(control, "ops", text)
        assert not control.sim["golive_confirmed"], text
    agent.post(control, "ops", "Coastline go-live confirmed in writing on 30 Nov 2026")
    assert control.sim["golive_confirmed"]


def test_cleanup_only_forgets_the_object_it_closed(tmp_path):
    store = Store(tmp_path / "state.db")
    store.remember("card:card_cloud:cto", "card", "card_new")
    store.forget("card:card_cloud:cto", "card_old")  # a late clean-up of the last run's card
    assert store.recall("card:card_cloud:cto")["awx_id"] == "card_new"
    store.forget("card:card_cloud:cto", "card_new")
    assert store.recall("card:card_cloud:cto") is None


@pack_present
def test_the_xero_add_on_is_read_and_never_written(control, cli, monkeypatch):
    seen = []
    state = {"xero": {"connected": True, "org": "Demo Company (Global)"},
             "receipt": {"checkedAt": "2026-12-03T05:31:08+00:00", "number": "MUNIA-DEMO-COASTLINE-0421",
                         "date": "2026-11-30", "due": "2026-12-14"}}
    monkeypatch.setattr(addons, "local_json", lambda url: seen.append(url) or (state if ":8765" in url else None))
    coastline, board = addons.side_apps()
    assert coastline["running"] and not board["running"]
    assert "go-live 30 Nov 2026, due 14 Dec 2026" in coastline["lines"][1]
    assert "Demo Company (Global)" in agent.route(control, "cfo", "Is this in Xero?").text
    assert all(url.startswith("http://127.0.0.1:") for url in seen) and cli.sent == []
    monkeypatch.setattr(addons, "local_json", lambda url: None)
    assert "not running" in agent.route(control, "cfo", "Is this in Xero?").text
