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
