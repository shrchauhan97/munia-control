"""Deterministic analysis and policy engine for the Munia Finance Control Center.

Every figure the app shows is computed here from the parsed data pack with Decimal
arithmetic. No language model takes part in any calculation. There is one clock:
the export date of the finance extract (`pack.as_of`). Nothing reads the wall clock.
"""
import calendar
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

from datapack import sheet_cite

ZERO = Decimal(0)
CENT = Decimal("0.01")

# Published by Airwallex: maximum for one local (NAPAS) payout to a bank account in Viet Nam.
VND_LOCAL_DOC = {
    "kind": "url",
    "url": "https://www.airwallex.com/docs/payouts/payout-network/bank-accounts/viet-nam",
    "label": "Airwallex docs, Viet Nam payouts",
}
VND_LOCAL_MAX = Decimal("499999999")
VND_DAILY_COMPLIANCE = Decimal("2400000000")

ROLES = {
    "ceo": {"handle": "@CEO", "name": "CEO", "title": "Founder and CEO"},
    "cfo": {"handle": "@CFO", "name": "CFO", "title": "Chief Financial Officer"},
    "cto": {"handle": "@CTO", "name": "CTO", "title": "Chief Technology Officer"},
    "priya": {"handle": "@Priya", "name": "Priya", "title": "Head of Marketing"},
    "ops": {"handle": "@Ops", "name": "Ops", "title": "Finance and delivery operations"},
}

# Who may do what. Asking is open to everyone. Moving money is open to no one.
PERMISSIONS = {
    "ask": {"ceo", "cfo", "cto", "priya", "ops"},
    "stage_invoice": {"cfo", "ops"},
    "finalize_invoice": {"cfo"},
    "confirm_golive": {"ops"},
    "approve_card": {"cfo"},
    "issue_card": {"cfo", "ops"},
    "release_payee": {"cfo"},
    "validate_beneficiaries": {"cfo", "ops"},
    "edit_policy": {"cfo"},
    "sync_xero": {"cfo", "ops"},
    "record_usage": {"cfo", "ops", "cto"},
    "execute_payout": set(),
    "execute_fx": set(),
}
PERMISSION_LABELS = {
    "ask": "Ask questions and read every figure",
    "stage_invoice": "Stage a draft invoice in Airwallex",
    "finalize_invoice": "Finalise an invoice",
    "confirm_golive": "Post written go-live confirmation",
    "approve_card": "Approve a card above the threshold",
    "issue_card": "Issue a card at or below the threshold",
    "release_payee": "Release a quarantined bank change",
    "validate_beneficiaries": "Check payee details with Airwallex",
    "edit_policy": "Change policy limits",
    "sync_xero": "Mirror a draft to Xero",
    "record_usage": "Send usage to the Airwallex meter",
    "execute_payout": "Release a payout",
    "execute_fx": "Convert currency or fix a rate",
}

HARD_GATE = {
    "payout": "I can't execute wire transfers through this tool — that needs to be done in the Airwallex Dashboard.",
    "payment": "I can't execute payments through this tool — that needs to be done in the Airwallex Dashboard.",
    "fx": "I can't execute FX conversions through this tool — that needs to be done in the Airwallex Dashboard.",
    "rate_lock": ("Rate locking isn't available — not through this tool and not on the Airwallex Dashboard. "
                  "The Airwallex Dashboard supports executing conversions at the prevailing market rate, "
                  "but there's no way to reserve or guarantee a rate."),
    "beneficiary": ("I can set up {name} as a beneficiary, but I can't execute transfers — that must be done "
                    "in the Airwallex Dashboard after the beneficiary is created."),
}
FX_DISCLAIMER = "This is informational only, not financial advice. Indicative rates may differ at execution time."


# ---------------------------------------------------------------- formatting

def q2(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def money(currency, amount, places=None):
    amount = Decimal(amount)
    if places is None:
        places = 0 if amount == amount.to_integral_value() else 2
    return f"{currency} {amount:,.{places}f}"


def short_usd(amount):
    amount = Decimal(amount)
    if abs(amount) >= 1_000_000:
        return f"USD {amount / 1_000_000:,.2f}M"
    if abs(amount) >= 10_000:
        return f"USD {amount / 1000:,.1f}k"
    return money("USD", q2(amount))


def dmy(value):
    return f"{value.day} {value:%b %Y}"


def month_key(value):
    return f"{value.year:04d}-{value.month:02d}"


def month_name(key):
    year, month = key.split("-")
    return f"{calendar.month_abbr[int(month)]} {year}"


def add_months(value, count):
    index = value.year * 12 + value.month - 1 + count
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


def next_business_day(value):
    while value.weekday() >= 5:
        value += timedelta(days=1)
    return value


def quarter_of(value):
    return value.year, (value.month - 1) // 3 + 1


def quarter_end(year, quarter):
    month = quarter * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def to_usd(pack, amount, currency, month=None):
    month = month or pack.latest_month()
    return Decimal(amount) / pack.rate(currency, month)


# ------------------------------------------------------------------- policy

def default_policy(pack):
    memo = pack.card_memo
    programs = memo["programs"]
    return {
        "card_approval_threshold_usd": int(memo["approval_threshold"]),
        "cap_cloud": int(programs["cloud"]["monthly"]),
        "cap_ads": int(programs["ads"]["monthly"]),
        "cap_software": int(programs["software"]["monthly"]),
        "cap_software_tx": int(programs["software"]["per_transaction"]),
        "cap_travel": int(programs["travel"]["monthly"]),
        "commission_percent": int(pack.schedule["partner"]["percent"]),
        "commission_basis": pack.schedule["partner"]["basis"],
    }


POLICY_LIMITS = {
    "card_approval_threshold_usd": (0, 1_000_000),
    "cap_cloud": (100, 1_000_000),
    "cap_ads": (100, 1_000_000),
    "cap_software": (100, 1_000_000),
    "cap_software_tx": (10, 1_000_000),
    "cap_travel": (100, 1_000_000),
    "commission_percent": (0, 100),
}


def default_sim():
    """Demo state that people or staged systems change during a run."""
    return {
        "golive_confirmed": False,
        "golive_date": None,
        "hoshino_usage_q1": 130000,
        "verified_payees": [],
        "approved_cards": [],
    }


def clean_policy(changes, current):
    """Validate a policy edit. Returns (new_policy, changed_keys) or raises ValueError."""
    policy = dict(current)
    changed = []
    for key, value in (changes or {}).items():
        if key == "commission_basis":
            if value not in ("collected", "invoiced"):
                raise ValueError("Commission basis is either collected or invoiced.")
        elif key in POLICY_LIMITS:
            low, high = POLICY_LIMITS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
                raise ValueError("Policy limits are whole numbers.")
            value = int(value)
            if not low <= value <= high:
                raise ValueError(f"{key} must be between {low:,} and {high:,}.")
        else:
            raise ValueError(f"Unknown policy setting: {key}")
        if policy.get(key) != value:
            policy[key] = value
            changed.append(key)
    return policy, changed


def can(role, permission):
    return role in PERMISSIONS.get(permission, set())


# -------------------------------------------------------------- receivables

def invoice_checks(pack):
    contract_currency = {c["customer"]: c for c in pack.customers}
    numbers = sorted(int(i["no"].rsplit("-", 1)[1]) for i in pack.invoices)
    present = set(numbers)
    prefix = pack.invoices[0]["no"].rsplit("-", 1)[0]
    gaps = [f"{prefix}-{n:04d}" for n in range(numbers[0], numbers[-1] + 1) if n not in present]

    mismatches = []
    for inv in pack.invoices:
        customer = contract_currency.get(inv["customer"])
        if not customer or customer["currency"] == inv["currency"]:
            continue
        periods = {"Monthly": 12, "Quarterly in advance": 4, "Annual in advance": 1}.get(customer["billing"], 12)
        contract_amount = customer["acv"] / periods if customer["acv"] else None
        month = month_key(inv["issued"])
        equivalent = None
        if contract_amount is not None:
            equivalent = q2(contract_amount / pack.rate(customer["currency"], month) * pack.rate(inv["currency"], month))
        mismatches.append({
            "invoice": inv["no"], "customer": inv["customer"], "billed_currency": inv["currency"],
            "billed": inv["amount"], "contract_currency": customer["currency"], "contract_amount": contract_amount,
            "equivalent": equivalent, "difference": q2(inv["amount"] - equivalent) if equivalent is not None else None,
            "note": inv["note"], "month": month, "cite": sheet_cite("Invoices", inv["row"]),
            "customer_cite": sheet_cite("Customers", customer["row"])})

    lifting = defaultdict(lambda: {"count": 0, "amount": ZERO, "usd": ZERO})
    for inv in pack.invoices:
        if inv["paid_on"] and inv["received"] is not None and inv["received"] < inv["amount"]:
            short = inv["amount"] - inv["received"]
            bucket = lifting[inv["currency"]]
            bucket["count"] += 1
            bucket["amount"] += short
            bucket["usd"] += to_usd(pack, short, inv["currency"], month_key(inv["paid_on"]))

    open_invoices = [i for i in pack.invoices if not i["paid_on"]]
    overdue = [dict(i, days_overdue=(pack.as_of - i["due"]).days, cite=sheet_cite("Invoices", i["row"]))
               for i in open_invoices if i["due"] < pack.as_of]
    return {
        "gaps": gaps, "mismatches": mismatches,
        "lifting": {k: {"count": v["count"], "amount": v["amount"], "usd": q2(v["usd"])} for k, v in lifting.items()},
        "open": open_invoices, "overdue": overdue}


def renewals(pack, within_days=90):
    limit = pack.as_of + timedelta(days=within_days)
    out = []
    for c in pack.customers:
        if c["renewal"] and c["status"].startswith("Live") and c["renewal"] <= limit:
            out.append({"customer": c["customer"], "currency": c["currency"], "acv": c["acv"],
                        "renewal": c["renewal"], "status": c["status"], "cite": sheet_cite("Customers", c["row"])})
    return sorted(out, key=lambda r: (r["renewal"], r["customer"]))


# ---------------------------------------------------------- cost of the path

WIRE_IN = re.compile(r"Incoming (\w{3}) wire ([\d,.]+) converted at DBS rate - (.+?) - ref (\S+)")


def bank_path_cost(pack):
    """What the DBS and Wise route cost between April and September, against indicative mid rates."""
    conversions, anomalies = [], []
    for row in pack.bank:
        match = WIRE_IN.match(row["description"])
        if not match:
            continue
        currency = match.group(1)
        foreign = Decimal(match.group(2).replace(",", ""))
        month = month_key(row["date"])
        mid = foreign if currency == "SGD" else foreign / pack.rate(currency, month) * pack.rate("SGD", month)
        entry = {"row": row["row"], "currency": currency, "foreign": foreign, "received_sgd": row["amount"],
                 "mid_sgd": q2(mid), "short_sgd": q2(mid - row["amount"]), "month": month,
                 "customer": match.group(3), "invoice": match.group(4), "cite": sheet_cite("Bank feed", row["row"])}
        (anomalies if currency == "SGD" else conversions).append(entry)

    spread_sgd = sum((c["short_sgd"] for c in conversions), ZERO)
    spread_usd = sum((c["short_sgd"] / pack.rate("SGD", c["month"]) for c in conversions), ZERO)
    mid_total = sum((c["mid_sgd"] for c in conversions), ZERO)
    by_currency = Counter(c["currency"] for c in conversions)

    wise_rows = [p for p in pack.supplier_payments if p["paid_from"].startswith("Wise")]
    wise_fees = sum((p["fee_usd"] for p in wise_rows), ZERO)
    wise_spread = sum((p["usd"] - p["amount"] / pack.rate(p["currency"], month_key(p["paid_on"])) for p in wise_rows), ZERO)
    vnd_paid = sum((p["amount"] for p in wise_rows if p["currency"] == "VND"), ZERO)
    usd_debited = sum((p["usd"] for p in wise_rows), ZERO)

    out_sgd = [b for b in pack.bank if b["description"].startswith("Transfer to Wise Business")]
    in_usd = {b["date"]: b for b in pack.bank if b["description"].startswith("Top-up from DBS")}
    topups, topup_cost = [], ZERO
    for leg in out_sgd:
        other = in_usd.get(leg["date"])
        if not other:
            continue
        month = month_key(leg["date"])
        mid_usd = -leg["amount"] / pack.rate("SGD", month)
        cost = mid_usd - other["amount"]
        topup_cost += cost
        topups.append({"date": leg["date"], "sgd": -leg["amount"], "usd": other["amount"], "cost_usd": q2(cost),
                       "rows": [leg["row"], other["row"]]})

    wires = [p for p in pack.supplier_payments if p["paid_from"].startswith("DBS")]
    wire_fees = sum((p["fee_usd"] for p in wires), ZERO)
    round_trips = [{"payee": p["payee"], "currency": p["currency"], "amount": p["amount"], "paid_on": p["paid_on"],
                    "cite": sheet_cite("Supplier payments", p["row"])} for p in wires]

    lifting = invoice_checks(pack)["lifting"]
    lifting_usd = sum((v["usd"] for v in lifting.values()), ZERO)
    anomaly_usd = sum((a["short_sgd"] / pack.rate("SGD", a["month"]) for a in anomalies), ZERO)
    lines = [
        {"key": "dbs_spread", "label": "DBS conversion of incoming JPY and AUD receipts",
         "detail": f"{len(conversions)} receipts ({by_currency['JPY']} JPY, {by_currency['AUD']} AUD) converted to SGD on arrival, "
                   f"{q2(spread_sgd / mid_total * 100)}% below the indicative mid rate",
         "native": money("SGD", q2(spread_sgd)), "usd": q2(spread_usd), "cite": sheet_cite("Bank feed", conversions[0]["row"])},
        {"key": "lifting", "label": "Fees deducted from incoming wires before they arrived",
         "detail": ", ".join(f"{money(k, v['amount'])} across {v['count']} invoices" for k, v in sorted(lifting.items())),
         "native": " and ".join(money(k, v["amount"]) for k, v in sorted(lifting.items())), "usd": q2(lifting_usd),
         "cite": sheet_cite("Invoices", 2)},
        {"key": "topup", "label": "SGD to USD when topping up Wise",
         "detail": f"{len(topups)} monthly top-ups, {money('SGD', sum((t['sgd'] for t in topups), ZERO))} sent",
         "native": money("USD", q2(topup_cost)), "usd": q2(topup_cost), "cite": sheet_cite("Bank feed", topups[0]["rows"][0])},
        {"key": "wise_spread", "label": "Wise USD to VND rate against indicative mid",
         "detail": f"{money('VND', vnd_paid)} paid to Vietnam in {len(wise_rows)} payouts",
         "native": money("USD", q2(wise_spread)), "usd": q2(wise_spread), "cite": sheet_cite("Supplier payments", wise_rows[0]["row"])},
        {"key": "wise_fees", "label": "Wise payout fees",
         "detail": f"Charged on each of {len(wise_rows)} payouts",
         "native": money("USD", q2(wise_fees)), "usd": q2(wise_fees), "cite": sheet_cite("Supplier payments", wise_rows[0]["row"])},
        {"key": "wire_fees", "label": "DBS outgoing wire fees",
         "detail": f"{len(wires)} wires to Tokyo and Sydney, paid from SGD after receipts in JPY and AUD were converted",
         "native": money("USD", q2(wire_fees)), "usd": q2(wire_fees), "cite": sheet_cite("Supplier payments", wires[0]["row"])},
    ]
    total = sum((line["usd"] for line in lines), ZERO)
    return {
        "lines": lines, "total_usd": q2(total), "annualised_usd": q2(total * 2),
        "months": len(pack.fx), "conversions": conversions, "anomalies": anomalies,
        "anomaly_usd": q2(anomaly_usd), "spread_sgd": q2(spread_sgd),
        "spread_percent": q2(spread_sgd / mid_total * 100), "wise_fees": q2(wise_fees),
        "wise_spread": q2(wise_spread), "topup_cost": q2(topup_cost), "vnd_paid": vnd_paid,
        "usd_debited": q2(usd_debited), "round_trips": round_trips, "lifting": lifting, "topups": topups}


# --------------------------------------------------------------- card replay

PROGRAM_OF_CATEGORY = {"Cloud infrastructure": "cloud", "Advertising": "ads", "Software": "software"}
PROGRAM_TITLES = {"cloud": "Cloud infrastructure card", "ads": "Advertising card",
                  "software": "Shared software card", "travel": "Sales travel cards"}
# Seen on the Singapore sandbox on 7 Dec 2026: a card created with a monthly limit only also gets this per-transaction limit.
SANDBOX_DEFAULT_PER_TRANSACTION = Decimal("10000")


def card_replay(pack, policy):
    """Replay April to September spend against the requested limits."""
    months = sorted(pack.fx)
    memo = pack.card_memo["programs"]
    caps = {"cloud": Decimal(policy["cap_cloud"]), "ads": Decimal(policy["cap_ads"]),
            "software": Decimal(policy["cap_software"]), "travel": Decimal(policy["cap_travel"])}
    per_tx = Decimal(policy["cap_software_tx"])
    threshold = Decimal(policy["card_approval_threshold_usd"])
    latest = pack.latest_month()

    programs = {}
    for key in ("cloud", "ads", "software"):
        currency = memo[key]["currency"]
        totals = {m: ZERO for m in months}
        rows = defaultdict(list)
        largest = None
        for tx in pack.card_spend:
            if PROGRAM_OF_CATEGORY.get(tx["category"]) != key:
                continue
            month = month_key(tx["date"])
            value = tx["amount"] if tx["currency"] == currency else (
                tx["amount"] / pack.rate(tx["currency"], month) * pack.rate(currency, month))
            totals[month] += value
            rows[month].append(tx["row"])
            if largest is None or value > largest["amount"]:
                largest = {"amount": q2(value), "merchant": tx["merchant"], "row": tx["row"], "month": month}
        series = [{"month": m, "total": q2(totals[m]), "over": q2(max(ZERO, totals[m] - caps[key])),
                   "rows": rows[m]} for m in months]
        peak = max(series, key=lambda s: s["total"])
        breaches = [s for s in series if s["over"] > 0]
        cap_usd = to_usd(pack, caps[key], currency, latest)
        programs[key] = {
            "key": key, "title": PROGRAM_TITLES[key], "owner": memo[key]["owner"], "currency": currency,
            "cap": caps[key], "requested_cap": memo[key]["monthly"], "cards": memo[key]["cards"],
            "series": series, "peak": peak, "breaches": breaches, "months": len(series),
            "declined_total": q2(sum((s["over"] for s in breaches), ZERO)), "largest": largest,
            "cap_usd": q2(cap_usd), "needs_cfo": cap_usd > threshold,
            "first": series[0]["total"], "growth_percent": q2((peak["total"] / series[0]["total"] - 1) * 100) if series[0]["total"] else ZERO,
        }

    software = programs["software"]
    software["per_transaction"] = per_tx
    software["over_per_transaction"] = [
        {"row": tx["row"], "date": tx["date"], "cardholder": tx["cardholder"], "merchant": tx["merchant"],
         "amount": tx["amount"], "currency": tx["currency"], "receipt": tx["receipt"],
         "cite": sheet_cite("Card spend", tx["row"])}
        for tx in pack.card_spend
        if tx["category"] == "Software" and tx["amount"] > per_tx]
    recurring = defaultdict(lambda: ZERO)
    for tx in pack.card_spend:
        if tx["category"] == "Software" and tx["amount"] <= per_tx:
            recurring[month_key(tx["date"])] += tx["amount"]
    software["recurring"] = [{"month": m, "total": q2(recurring[m])} for m in months]

    travel_currency = memo["travel"]["currency"]
    person_month = defaultdict(lambda: ZERO)
    person_rows = defaultdict(list)
    for tx in pack.card_spend:
        if tx["category"] != "Travel":
            continue
        month = month_key(tx["date"])
        value = tx["amount"] / pack.rate(tx["currency"], month) * pack.rate(travel_currency, month)
        person_month[(tx["cardholder"], month)] += value
        person_rows[(tx["cardholder"], month)].append(tx["row"])
    travel_series = [{"cardholder": who, "month": m, "total": q2(v), "over": q2(max(ZERO, v - caps["travel"])),
                      "rows": person_rows[(who, m)]} for (who, m), v in sorted(person_month.items(), key=lambda kv: (kv[0][1], kv[0][0]))]
    travel_cap_usd = to_usd(pack, caps["travel"], travel_currency, latest)
    programs["travel"] = {
        "key": "travel", "title": PROGRAM_TITLES["travel"], "owner": memo["travel"]["owner"],
        "currency": travel_currency, "cap": caps["travel"], "requested_cap": memo["travel"]["monthly"],
        "cards": memo["travel"]["cards"], "series": travel_series,
        "breaches": [s for s in travel_series if s["over"] > 0], "months": len(travel_series),
        "peak": max(travel_series, key=lambda s: s["total"]),
        "declined_total": q2(sum((s["over"] for s in travel_series), ZERO)),
        "cap_usd": q2(travel_cap_usd), "needs_cfo": travel_cap_usd > threshold,
        "cardholders": sorted({who for who, _ in person_month}),
    }

    missing = [{"row": tx["row"], "date": tx["date"], "cardholder": tx["cardholder"], "merchant": tx["merchant"],
                "currency": tx["currency"], "amount": tx["amount"], "note": tx["note"],
                "cite": sheet_cite("Card spend", tx["row"])} for tx in pack.card_spend if not tx["receipt"]]
    by_person = defaultdict(lambda: ZERO)
    for tx in pack.card_spend:
        by_person[tx["cardholder"]] += to_usd(pack, tx["amount"], tx["currency"], month_key(tx["date"]))
    personal_total = sum(by_person.values(), ZERO)
    reimbursed = sum((-b["amount"] for b in pack.bank if b["description"].startswith("Expense reimbursement")), ZERO)
    top = max(by_person.items(), key=lambda kv: kv[1])
    return {"programs": programs, "missing_receipts": missing, "threshold": threshold,
            "personal_total_usd": q2(personal_total), "reimbursed_sgd": q2(reimbursed),
            "largest_personal": {"cardholder": top[0], "usd": q2(top[1])},
            "transactions": len(pack.card_spend), "months": months}


# ---------------------------------------------------------------- commission

def partner_commission(pack, policy):
    percent = Decimal(policy["commission_percent"]) / 100
    partner = pack.schedule["partner"]
    contract = {c["customer"]: c["currency"] for c in pack.customers}
    invoiced, collected, excluded = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO), []
    for inv in pack.invoices:
        if contract.get(inv["customer"]) != "AUD":
            continue
        if inv["currency"] != "AUD":
            excluded.append({"invoice": inv["no"], "customer": inv["customer"], "currency": inv["currency"],
                             "amount": inv["amount"], "cite": sheet_cite("Invoices", inv["row"])})
            continue
        invoiced[quarter_of(inv["issued"])] += inv["amount"]
        if inv["paid_on"]:
            collected[quarter_of(inv["paid_on"])] += inv["received"]

    paid = []
    for p in pack.supplier_payments:
        if "channel partner" not in p["payee"]:
            continue
        year, quarter = quarter_of(p["paid_on"])
        for_quarter = (year, quarter - 1) if quarter > 1 else (year - 1, 4)
        on_collected = q2(collected[for_quarter] * percent)
        on_invoiced = q2(invoiced[for_quarter] * percent)
        paid.append({"quarter": f"Q{for_quarter[1]} {for_quarter[0]}", "paid": p["amount"], "paid_on": p["paid_on"],
                     "invoiced": invoiced[for_quarter], "collected": collected[for_quarter],
                     "on_invoiced": on_invoiced, "on_collected": on_collected,
                     "overpaid": q2(p["amount"] - on_collected), "matches_invoiced": p["amount"] == on_invoiced,
                     "cite": sheet_cite("Supplier payments", p["row"])})

    year, quarter = quarter_of(pack.as_of)
    base = collected[(year, quarter)] if policy["commission_basis"] == "collected" else invoiced[(year, quarter)]
    due_by = quarter_end(year, quarter) + timedelta(days=partner.get("within_days", 30))
    return {"percent": Decimal(policy["commission_percent"]), "basis": policy["commission_basis"], "paid": paid,
            "next": {"quarter": f"Q{quarter} {year}", "base": base, "amount": q2(base * percent), "due_by": due_by,
                     "collected": collected[(year, quarter)], "invoiced": invoiced[(year, quarter)]},
            "excluded": excluded, "cite": partner["cite"]}


# -------------------------------------------------------------------- budget

def standing_amounts(pack):
    """Usual monthly amount per supplier, taken as the most common non-zero amount paid."""
    seen = defaultdict(list)
    for p in pack.supplier_payments:
        if p["amount"] > 0:
            seen[(p["payee"], p["currency"])].append(p["amount"])
    return {key: Counter(values).most_common(1)[0][0] for key, values in seen.items()}


def budget_check(pack):
    standing = standing_amounts(pack)
    studio_month = pack.schedule["studio"]["amount"]
    contractors_month = sum((v for (payee, _), v in standing.items() if payee.startswith("ML contractor")), ZERO)
    rate = pack.average_rate("VND")
    stated_total = sum((t["budget"] for t in pack.teams), ZERO)
    headcount = sum(t["headcount"] for t in pack.teams)
    flagged = []
    for team in pack.teams:
        if "VND" not in team["main_spend"]:
            continue
        monthly = studio_month if "studio" in team["team"].lower() else contractors_month
        annual_vnd = monthly * 12
        if team["budget"] * 1000 != annual_vnd:
            continue
        flagged.append({"team": team["team"], "stated": team["budget"], "monthly_vnd": monthly,
                        "annual_vnd": annual_vnd, "usd": q2(annual_vnd / rate), "headcount": team["headcount"],
                        "cite": sheet_cite("Teams and budgets", team["row"])})
    stated_flagged = sum((f["stated"] for f in flagged), ZERO)
    actual_flagged = sum((f["usd"] for f in flagged), ZERO)
    return {"flagged": flagged, "stated_total": stated_total, "stated_flagged": stated_flagged,
            "actual_flagged": actual_flagged, "overstated": stated_flagged - actual_flagged,
            "corrected_total": stated_total - stated_flagged + actual_flagged,
            "vnd_rate": q2(rate), "headcount": headcount,
            "column": pack.raw["Teams and budgets"][0][4] if pack.raw.get("Teams and budgets") else "FY26 budget (USD)"}


# ---------------------------------------------------------------- contracts

def hoshino_view(pack, usage):
    h = pack.hoshino
    quarters = []
    for index in range(4):
        start = add_months(h["term_start"], 3 * index)
        fees = []
        for offset in range(3):
            month_start = add_months(start, offset)
            band = next(b for b in h["ramp"] if b["start"] <= month_start <= b["end"])
            fees.append(band["monthly_fee"])
        end = add_months(start, 3) - timedelta(days=1)
        quarters.append({"n": index + 1, "start": start, "end": end, "months": fees, "base": sum(fees, ZERO),
                         "issue": start, "due": start + timedelta(days=h["net_days"])})
    usage = int(usage)
    over_units = max(0, usage - h["included_per_quarter"])
    first = quarters[0]
    return {
        "customer": h["customer"], "reference": h["reference"], "currency": h["currency"], "po": h["po"],
        "net_days": h["net_days"], "quarters": quarters, "year_total": sum((q["base"] for q in quarters), ZERO),
        "included": h["included_per_quarter"], "overage_rate": h["overage_rate"], "usage": usage,
        "overage_units": over_units, "overage": Decimal(over_units) * h["overage_rate"],
        "overage_invoice_after": first["end"], "signed": h["signed"], "tax_exclusive": h["tax_exclusive"],
        "cite": h["cite"], "q1": first,
    }


def coastline_view(pack, sim):
    c = pack.coastline
    milestone = c["subscription"] + c["on_golive"]
    net = timedelta(days=c["net_days"])

    def scenario(confirmed):
        due = confirmed + net
        return {"confirmed": confirmed, "due": due, "month": month_key(due)}

    december_end = date(c["target"].year, 12, 31)
    confirmed = date.fromisoformat(sim["golive_date"]) if sim.get("golive_confirmed") and sim.get("golive_date") else None
    slip = c["target"] + timedelta(weeks=3)
    deposit_invoiced = [i for i in pack.invoices if i["customer"].startswith("Coastline")]
    last_invoice = max(pack.invoices, key=lambda i: i["issued"])
    return {
        "customer": c["customer"], "reference": c["reference"], "currency": "AUD", "net_days": c["net_days"],
        "subscription": c["subscription"], "on_golive": c["on_golive"], "milestone": milestone,
        "deposit": c["on_signing"], "deposit_issue": c["effective"], "deposit_due": c["effective"] + net,
        "deposit_invoiced": bool(deposit_invoiced), "last_invoice": last_invoice["no"],
        "last_invoice_cite": sheet_cite("Invoices", last_invoice["row"]),
        "target": scenario(c["target"]), "slip": scenario(slip),
        "latest_for_december": december_end - net, "december": month_key(december_end),
        "confirmed": scenario(confirmed) if confirmed else None,
        "definition": c["golive_definition"], "signed": c["signed"], "cite": c["cite"],
        "tax_exclusive": c["tax_exclusive"], "effective": c["effective"],
    }


def orchard_view(pack):
    o = pack.orchard
    listing = next((c for c in pack.customers if c["customer"].startswith("Orchard")), None)
    return {"customer": o["customer"], "reference": o["reference"], "monthly": o["monthly_fee"],
            "annual": o["monthly_fee"] * 12, "currency": o["currency"], "valid_until": o["valid_until"],
            "status_line": o["status_line"], "signed": o["signed"], "blank_signatures": o["blank_signatures"],
            "issued": o["issued"], "cite": o["cite"],
            "listing": {"status": listing["status"], "cite": sheet_cite("Customers", listing["row"])} if listing else None}


# -------------------------------------------------------------- supplier run

def supplier_controls(pack, sim, run_month=None):
    """Next supplier run plus the incidents the hand-paid process produced."""
    standing = standing_amounts(pack)
    start = pack.as_of + timedelta(days=1)
    run_month = run_month or month_key(start)
    year, month = (int(part) for part in run_month.split("-"))
    schedule = pack.schedule

    paid = defaultdict(list)
    for p in pack.supplier_payments:
        if p["amount"] > 0:
            paid[(p["payee"], month_key(p["paid_on"]))].append(p)
    duplicates = []
    for (payee, when), rows in sorted(paid.items(), key=lambda kv: kv[0][1]):
        if len(rows) > 1:
            later = [p for p in pack.supplier_payments if p["payee"] == payee and p["paid_on"] > rows[-1]["paid_on"]]
            offset = next((p for p in later if p["amount"] == 0), None)
            duplicates.append({"payee": payee, "month": when, "amount": rows[0]["amount"], "currency": rows[0]["currency"],
                               "dates": [r["paid_on"] for r in rows], "rows": [r["row"] for r in rows],
                               "note": rows[-1]["note"], "cites": [sheet_cite("Supplier payments", r["row"]) for r in rows],
                               "offset": {"row": offset["row"], "note": offset["note"],
                                          "cite": sheet_cite("Supplier payments", offset["row"])} if offset else None})

    bank_changes = []
    for p in pack.supplier_payments:
        if "Bank details changed" in p["note"]:
            after = [x for x in pack.supplier_payments if x["payee"] == p["payee"] and x["paid_on"] >= p["paid_on"] and x["amount"] > 0]
            bank_changes.append({"payee": p["payee"], "note": p["note"], "row": p["row"],
                                 "cite": sheet_cite("Supplier payments", p["row"]),
                                 "paid_since": sum((x["amount"] for x in after), ZERO), "payments_since": len(after),
                                 "currency": p["currency"], "later_rows": [x["row"] for x in after],
                                 "verified": p["payee"] in sim.get("verified_payees", [])})
    quarantined = {b["payee"] for b in bank_changes if not b["verified"]}

    lines = []
    studio_due = next_business_day(date(year, month, schedule["studio"]["day"]))
    lines.append({"payee": schedule["studio"]["payee"], "currency": "VND", "amount": schedule["studio"]["amount"],
                  "due": studio_due, "cite": schedule["studio"]["cite"]})
    contractor_due = next_business_day(date(year, month, schedule["contractors"]["day"]))
    for (payee, currency), amount in sorted(standing.items()):
        if payee.startswith("ML contractor"):
            lines.append({"payee": payee, "currency": currency, "amount": amount, "due": contractor_due,
                          "cite": schedule["contractors"]["cite"]})
    for line in lines:
        flags = []
        if line["currency"] == "VND" and line["amount"] > VND_LOCAL_MAX:
            flags.append({"key": "rail", "text": f"Above the {money('VND', VND_LOCAL_MAX)} maximum for one local transfer. Route to be confirmed."})
        if line["payee"] in quarantined:
            flags.append({"key": "bank_change", "text": "Bank details changed by email. Quarantined until verified."})
        line["flags"] = flags
        line["service_month"] = run_month
        line["state"] = "held" if any(f["key"] == "bank_change" for f in flags) else "human"
    total = sum((line["amount"] for line in lines), ZERO)
    return {"run_month": run_month, "lines": lines, "total": total, "currency": "VND",
            "total_usd": q2(to_usd(pack, total, "VND")), "duplicates": duplicates, "bank_changes": bank_changes,
            "rail_max": VND_LOCAL_MAX, "rail_cite": VND_LOCAL_DOC, "daily_compliance": VND_DAILY_COMPLIANCE,
            "studio_cite": schedule["studio"]["cite"], "contractor_cite": schedule["contractors"]["cite"],
            "studio_amount": schedule["studio"]["amount"],
            "contractor_total": sum((l["amount"] for l in lines if l["payee"].startswith("ML contractor")), ZERO)}


def duplicate_check(run, payee, service_month):
    """A second line for the same payee and service month is refused."""
    matches = [l for l in run["lines"] if l["payee"].lower() == payee.lower() and l["service_month"] == service_month]
    return {"blocked": bool(matches), "payee": payee, "service_month": service_month,
            "rule": "One payment per payee per service month", "existing": matches[:1]}


# ----------------------------------------------------------- forward flows

OPERATING = ("Rent", "DBS account and GIRO charges", "Insurance premium", "CPF contribution",
             "Accounting and corporate secretary fees", "Payroll GIRO")
PERIOD_MONTHS = {"Monthly": 1, "Quarterly in advance": 3, "Annual in advance": 12}


def forward_view(pack, policy, sim, months_ahead=4):
    """Contracted money in and scheduled money out by currency for the months after the extract."""
    start = pack.as_of + timedelta(days=1)
    months = [month_key(add_months(start.replace(day=1), i)) for i in range(months_ahead)]
    last_month = months[-1]
    end = date(int(last_month[:4]), int(last_month[5:]), calendar.monthrange(int(last_month[:4]), int(last_month[5:]))[1])
    lines = []

    def add(direction, currency, amount, when, label, basis, cite, state="firm", note=""):
        lines.append({"dir": direction, "currency": currency, "amount": Decimal(amount), "date": when,
                      "month": month_key(when) if when else None, "label": label, "basis": basis, "cite": cite,
                      "state": state, "note": note})

    for inv in pack.invoices:
        if inv["paid_on"]:
            continue
        cite = sheet_cite("Invoices", inv["row"])
        if inv["due"] < start:
            add("in", inv["currency"], inv["amount"], None, inv["customer"], "Overdue invoice " + inv["no"], cite,
                state="overdue", note=inv["note"])
        elif inv["due"] <= end:
            add("in", inv["currency"], inv["amount"], inv["due"], inv["customer"], "Open invoice " + inv["no"], cite)

    for customer in pack.customers:
        period = PERIOD_MONTHS.get(customer["billing"])
        history = [i for i in pack.invoices if i["customer"] == customer["customer"]]
        if not (customer["status"].startswith("Live") and customer["acv"] and period and history):
            continue
        amount = customer["acv"] * period / 12
        last = max(i["issued"] for i in history)
        cite = sheet_cite("Customers", customer["row"])
        step = 1
        while True:
            issue = add_months(last, period * step)
            step += 1
            due = issue + timedelta(days=customer["terms"])
            if issue > end:
                break
            if due > end:
                continue
            if customer["renewal"] and issue > customer["renewal"]:
                add("in", customer["currency"], amount, due, customer["customer"], "Renewal not signed", cite,
                    state="renewal", note=f"Contract ends {dmy(customer['renewal'])}")
            else:
                add("in", customer["currency"], amount, due, customer["customer"], "Scheduled billing", cite)

    hoshino = hoshino_view(pack, sim["hoshino_usage_q1"])
    for quarter in hoshino["quarters"]:
        if quarter["due"] <= end:
            add("in", "JPY", quarter["base"], quarter["due"], hoshino["customer"],
                f"Signed order, quarter {quarter['n']} in advance", hoshino["cite"])
    coastline = coastline_view(pack, sim)
    add("in", "AUD", coastline["deposit"], coastline["deposit_due"], coastline["customer"],
        "Signed order, instalment on signing (not yet invoiced)", coastline["cite"])
    if coastline["confirmed"]:
        if coastline["confirmed"]["due"] <= end:
            add("in", "AUD", coastline["milestone"], coastline["confirmed"]["due"], coastline["customer"],
                "Signed order, go-live confirmed", coastline["cite"])
        else:
            add("in", "AUD", coastline["milestone"], None, coastline["customer"],
                "Signed order, go-live confirmed, due after this view", coastline["cite"], state="beyond")
    else:
        add("in", "AUD", coastline["milestone"], coastline["target"]["due"], coastline["customer"],
            "Held until go-live is confirmed in writing", coastline["cite"], state="held",
            note=f"If confirmed on the target date, {dmy(coastline['target']['confirmed'])}")

    controls = supplier_controls(pack, sim)
    schedule = pack.schedule
    for key in months:
        year, month = int(key[:4]), int(key[5:])
        add("out", "VND", schedule["studio"]["amount"], next_business_day(date(year, month, schedule["studio"]["day"])),
            schedule["studio"]["payee"], "Supplier schedule", schedule["studio"]["cite"])
        add("out", "VND", controls["contractor_total"], next_business_day(date(year, month, schedule["contractors"]["day"])),
            schedule["contractors"]["payee"], "Supplier schedule", schedule["contractors"]["cite"])
        if month in (1, 4, 7, 10):
            add("out", "JPY", schedule["legal"]["amount"], next_business_day(date(year, month, 1)) + timedelta(days=1),
                schedule["legal"]["payee"], "Supplier schedule, first week of the quarter", schedule["legal"]["cite"])
    commission = partner_commission(pack, policy)
    if commission["next"]["due_by"] <= end and commission["next"]["amount"] > 0:
        add("out", "AUD", commission["next"]["amount"], commission["next"]["due_by"], schedule["partner"]["payee"],
            f"{commission['percent']}% of AUD {commission['basis']} in {commission['next']['quarter']}", schedule["partner"]["cite"])

    latest = pack.latest_month()
    operating = defaultdict(lambda: ZERO)
    operating_row = {}
    for row in pack.bank:
        if month_key(row["date"]) != latest:
            continue
        for name in OPERATING:
            if row["description"].startswith(name):
                operating[name] += -row["amount"]
                operating_row[name] = row["row"]
    cards = defaultdict(lambda: ZERO)
    for tx in pack.card_spend:
        if month_key(tx["date"]) == latest:
            cards[tx["currency"]] += tx["amount"]
    for key in months:
        year, month = int(key[:4]), int(key[5:])
        mid = date(year, month, 15)
        for name, amount in operating.items():
            add("out", "SGD", amount, mid, name, f"Run rate from the {month_name(latest)} bank feed",
                sheet_cite("Bank feed", operating_row[name]), state="runrate")
        for currency, amount in cards.items():
            add("out", currency, amount, mid, "Card spend", f"Run rate from {month_name(latest)} card spend",
                sheet_cite("Card spend", 2), state="runrate")

    currencies = ["JPY", "AUD", "SGD", "USD", "VND"]
    matrix = {c: {m: {"in": ZERO, "out": ZERO, "held": ZERO, "renewal": ZERO} for m in months} for c in currencies}
    overdue = defaultdict(lambda: ZERO)
    for line in lines:
        if line["state"] == "overdue":
            overdue[line["currency"]] += line["amount"]
            continue
        if not line["month"] or line["month"] not in months:
            continue
        cell = matrix[line["currency"]][line["month"]]
        if line["state"] == "held":
            cell["held"] += line["amount"]
        elif line["state"] == "renewal":
            cell["renewal"] += line["amount"]
        else:
            cell[line["dir"]] += line["amount"]
    rows = []
    for currency in currencies:
        cells = []
        for m in months:
            cell = matrix[currency][m]
            cells.append({"month": m, "in": cell["in"], "out": cell["out"], "net": cell["in"] - cell["out"],
                          "held": cell["held"], "renewal": cell["renewal"]})
        total_in = sum((c["in"] for c in cells), ZERO)
        total_out = sum((c["out"] for c in cells), ZERO)
        rows.append({"currency": currency, "cells": cells, "in": total_in, "out": total_out, "net": total_in - total_out,
                     "net_usd": q2(to_usd(pack, total_in - total_out, currency)), "overdue": overdue.get(currency, ZERO),
                     "position": "long" if total_in > total_out else "short"})
    totals = []
    for m in months:
        inflow = sum((to_usd(pack, matrix[c][m]["in"], c) for c in currencies), ZERO)
        outflow = sum((to_usd(pack, matrix[c][m]["out"], c) for c in currencies), ZERO)
        held = sum((to_usd(pack, matrix[c][m]["held"], c) for c in currencies), ZERO)
        totals.append({"month": m, "in_usd": q2(inflow), "out_usd": q2(outflow), "net_usd": q2(inflow - outflow),
                       "held_usd": q2(held)})
    window_end = pack.as_of + timedelta(days=30)
    window = {"from": start, "to": window_end, "in_usd": ZERO, "out_usd": ZERO, "lines_in": [], "lines_out": []}
    for line in lines:
        if line["date"] and start <= line["date"] <= window_end and line["state"] in ("firm", "runrate"):
            usd = to_usd(pack, line["amount"], line["currency"])
            window["in_usd" if line["dir"] == "in" else "out_usd"] += usd
            window["lines_in" if line["dir"] == "in" else "lines_out"].append(line)
    window["in_usd"], window["out_usd"] = q2(window["in_usd"]), q2(window["out_usd"])
    window["net_usd"] = window["in_usd"] - window["out_usd"]
    for key in ("lines_in", "lines_out"):
        window[key].sort(key=lambda l: (l["date"], l["label"]))
    december = coastline["december"]
    aud_december = next(c for c in matrix["AUD"].items() if c[0] == december)[1] if december in months else None
    return {"months": months, "rows": rows, "totals": totals, "lines": lines, "window": window,
            "rate_month": latest, "december": december,
            "december_aud": {"firm": aud_december["in"], "held": aud_december["held"]} if aud_december else None,
            "basis_note": f"USD equivalents use the {month_name(latest)} indicative rates in the extract."}


# ----------------------------------------------------------------- findings

def build_items(pack, policy, sim, staged):
    """The release queue. `staged` maps item id to a receipt once an action has run."""
    staged = staged or {}
    hoshino = hoshino_view(pack, sim["hoshino_usage_q1"])
    coastline = coastline_view(pack, sim)
    orchard = orchard_view(pack)
    replay = card_replay(pack, policy)
    controls = supplier_controls(pack, sim)
    checks = invoice_checks(pack)
    approved = set(sim.get("approved_cards", []))
    items = []

    def item(identifier, finding, title, amount, lane, state, reason, action=None, more=None, cite=None, sub=""):
        receipt = staged.get(identifier)
        entry = {"id": identifier, "finding": finding, "title": title, "amount": amount, "lane": lane, "state": state,
                 "reason": reason, "action": action, "more": more or [], "cite": cite, "sub": sub, "receipt": receipt}
        items.append(entry)
        return entry

    def invoice_item(identifier, finding, title, amount, reason, cite, sub, held=None):
        receipt = staged.get(identifier)
        if held:
            return item(identifier, finding, title, amount, "held", held[0], held[1], held[2], cite=cite, sub=sub)
        if receipt:
            draft = receipt.get("mode") == "live" and receipt.get("status") == "DRAFT"
            return item(identifier, finding, title, amount, "done", receipt.get("state") or "Draft in sandbox", reason,
                        {"key": "finalize_invoice", "label": "Finalise", "permission": "finalize_invoice"} if draft else None,
                        cite=cite, sub=sub)
        return item(identifier, finding, title, amount, "ready", "Ready to stage", reason,
                    {"key": "stage_invoice", "label": "Stage draft", "permission": "stage_invoice"}, cite=cite, sub=sub)

    q1 = hoshino["q1"]
    invoice_item("hoshino_q1", "T3", "Hoshino Retail Group, first quarter in advance",
                 {"currency": "JPY", "value": q1["base"]},
                 f"Signed order. PO {hoshino['po']} is on the draft. Net {hoshino['net_days']}.", hoshino["cite"],
                 f"Issue {dmy(q1['issue'])}, due {dmy(q1['due'])}")
    invoice_item("coastline_deposit", "T2", "Coastline Health, instalment on signing",
                 {"currency": "AUD", "value": coastline["deposit"]},
                 f"Billable since {dmy(coastline['deposit_issue'])}. Not in the invoice list.", coastline["cite"],
                 f"Net {coastline['net_days']}, due {dmy(coastline['deposit_due'])}")
    held = None
    if not coastline["confirmed"]:
        held = ("Held for go-live proof", "Waiting for written confirmation that the integration is live in production.",
                {"key": "confirm_golive", "label": "Post go-live confirmation", "permission": "confirm_golive"})
    sub = (f"Confirmed {dmy(coastline['confirmed']['confirmed'])}, due {dmy(coastline['confirmed']['due'])}"
           if coastline["confirmed"] else f"Target {dmy(coastline['target']['confirmed'])}, then net {coastline['net_days']}")
    invoice_item("coastline_golive", "T2", "Coastline Health, subscription and go-live instalment",
                 {"currency": "AUD", "value": coastline["milestone"]},
                 "Go-live confirmed in writing by Ops." if coastline["confirmed"] else "", coastline["cite"], sub, held)

    item("orchard", "T1", "Orchard Cooperative, monthly subscription", {"currency": "SGD", "value": orchard["monthly"]},
         "blocked", "Blocked from billing", f"Unsigned quote. Valid until {dmy(orchard['valid_until'])}.",
         cite=orchard["cite"], sub="Pipeline only")

    for inv in checks["overdue"]:
        if "PO" in inv["note"]:
            item("nishikawa_po", "T3", f"{inv['customer']}, {inv['no']}", {"currency": inv["currency"], "value": inv["amount"]},
                 "held", "Needs the customer's PO", f"{inv['days_overdue']} days overdue at the extract date. Reissue once the PO number is on file.",
                 cite=inv["cite"], sub=f"Due {dmy(inv['due'])}")

    for key in ("cloud", "ads", "software", "travel"):
        program = replay["programs"][key]
        identifier = f"card_{key}"
        count = program["cards"]
        amount = {"currency": program["currency"], "value": program["cap"], "per": "month" if count == 1 else "month each"}
        title = program["title"] if count == 1 else f"{count} sales travel cards"
        breach = len(program["breaches"])
        unit = "months" if key != "travel" else "person-months"
        replay_note = (f"Replay: {breach} of {program['months']} {unit} over this limit."
                       if breach else f"Replay: no {unit} over this limit.")
        receipt = staged.get(identifier)
        if receipt:
            item(identifier, "T5", title, amount, "done", receipt.get("state") or "Issued in sandbox", replay_note,
                 cite=pack.card_memo["cite"],
                 sub=f"Owner: {program['owner']}")
        elif program["needs_cfo"] and identifier not in approved:
            item(identifier, "T5", title, amount, "held", "Needs CFO approval",
                 f"Above {money('USD', policy['card_approval_threshold_usd'])} a month. {replay_note}",
                 {"key": "approve_card", "label": "Approve and issue", "permission": "approve_card"},
                 cite=pack.card_memo["cite"], sub=f"Owner: {program['owner']}")
        else:
            item(identifier, "T5", title, amount, "ready", "Ready to issue",
                 f"At or below the approval threshold. {replay_note}",
                 {"key": "issue_card", "label": "Issue", "permission": "issue_card"},
                 cite=pack.card_memo["cite"], sub=f"Owner: {program['owner']}")

    for change in controls["bank_changes"]:
        identifier = "payee_" + re.sub(r"[^a-z0-9]+", "_", change["payee"].lower()).strip("_")
        if change["verified"]:
            item(identifier, "T4", f"{change['payee']}, bank details", None, "done", "Verified by CFO",
                 "Call-back verification recorded.", cite=change["cite"])
        else:
            item(identifier, "T4", f"{change['payee']}, bank details changed by email", None, "held", "Quarantined",
                 f"{money(change['currency'], change['paid_since'])} has gone to the new account in {change['payments_since']} payments without verification.",
                 {"key": "release_payee", "label": "Record verification", "permission": "release_payee"},
                 cite=change["cite"])
    item("supplier_run", "T4", f"Vietnam supplier run, {month_name(controls['run_month'])}",
         {"currency": "VND", "value": controls["total"]}, "human", "Human release only",
         "Prepared and checked here. Released by a person in the Airwallex Dashboard.",
         {"key": "request_payout", "label": "Ask to pay automatically", "permission": "ask"},
         more=[{"key": "validate_beneficiaries", "label": "Check payee details", "permission": "validate_beneficiaries"}],
         cite=controls["studio_cite"], sub=f"{len(controls['lines'])} payees, 25th and 28th")
    item("fx_conversion", "T4", "Currency conversion and rate fixing", None, "human", "Human release only",
         "The agent quotes indicative rates. It cannot convert or fix a rate.",
         {"key": "request_fx", "label": "Ask to convert", "permission": "ask"}, sub="USD to VND")
    return items


def build_findings(pack, policy, sim, staged=None):
    """The seven findings, each with evidence, a CEO read, a CFO read and its queue items."""
    items = build_items(pack, policy, sim, staged)
    by_finding = defaultdict(list)
    for entry in items:
        by_finding[entry["finding"]].append(entry["id"])
    hoshino = hoshino_view(pack, sim["hoshino_usage_q1"])
    coastline = coastline_view(pack, sim)
    orchard = orchard_view(pack)
    replay = card_replay(pack, policy)
    controls = supplier_controls(pack, sim)
    checks = invoice_checks(pack)
    budget = budget_check(pack)
    commission = partner_commission(pack, policy)
    renewing = renewals(pack)
    findings = []

    def tone_of(ids):
        lanes = {entry["lane"] for entry in items if entry["id"] in ids}
        for lane in ("held", "blocked", "human", "ready", "done"):
            if lane in lanes:
                return lane
        return "flag"

    # 1 Orchard
    findings.append({
        "id": "T1", "title": "An unsigned quote that reads like revenue",
        "subject": f"{orchard['customer']}, quote {orchard['reference']}",
        "figure": {"value": money("SGD", orchard["annual"]), "note": "a year, kept in pipeline"},
        "state": {"word": "Blocked from billing", "tone": "blocked"},
        "evidence": [
            {"text": f"The quote is stamped “{orchard['status_line']}”. Both signature lines are blank. "
                     f"{money('SGD', orchard['monthly'])} a month, valid until {dmy(orchard['valid_until'])}.", "cite": orchard["cite"]},
            {"text": f"The customer list carries it as “{orchard['listing']['status']}”.", "cite": orchard["listing"]["cite"]},
        ],
        "ceo": f"{money('SGD', orchard['annual'])} a year stays in pipeline until Orchard signs. The board number carries signed contracts only.",
        "cfo": "The signature check runs before any billing step. No customer record, invoice or receivable is created from a quote.",
        "items": by_finding["T1"], "ask": "Invoice Orchard Cooperative for October",
    })

    # 2 Coastline
    confirmed = coastline["confirmed"]
    if confirmed:
        in_december = confirmed["month"] == coastline["december"]
        state = {"word": "Go-live confirmed", "tone": "ready"}
        ceo = (f"Go-live was confirmed on {dmy(confirmed['confirmed'])}, so {money('AUD', coastline['milestone'])} falls due on "
               f"{dmy(confirmed['due'])}. " + ("That is inside December." if in_december else "That is outside December."))
    else:
        state = {"word": "Held for go-live proof", "tone": "held"}
        ceo = (f"December carries Coastline only if go-live is confirmed in writing by {dmy(coastline['latest_for_december'])}. "
               f"A three-week slip moves {money('AUD', coastline['milestone'])} to {dmy(coastline['slip']['due'])}.")
    findings.append({
        "id": "T2", "title": (f"{money('AUD', coastline['milestone'])} that can be invoiced now go-live is confirmed" if confirmed
                              else f"{money('AUD', coastline['milestone'])} that cannot be invoiced yet"),
        "subject": f"{coastline['customer']}, order {coastline['reference']}",
        "figure": {"value": money("AUD", coastline["milestone"]), "note": "subscription and go-live fee"},
        "state": state,
        "evidence": [
            {"text": f"{money('AUD', coastline['subscription'])} subscription and {money('AUD', coastline['on_golive'])} implementation balance "
                     f"are invoiced on the Go-Live Date, net {coastline['net_days']} days. Go-live is defined as "
                     f"“{coastline['definition'][0].lower() + coastline['definition'][1:]}”. Target {dmy(coastline['target']['confirmed'])}.",
             "cite": coastline["cite"]},
            {"text": f"{money('AUD', coastline['deposit'])} was billable on signing, {dmy(coastline['effective'])}. "
                     f"The invoice list ends at {coastline['last_invoice']} with no Coastline invoice.",
             "cite": coastline["last_invoice_cite"]},
        ],
        "ceo": ceo,
        "cfo": ((f"Ops posted the written confirmation, so the {money('AUD', coastline['milestone'])} invoice is released to stage. "
                 if confirmed else
                 f"The {money('AUD', coastline['milestone'])} invoice is held until Ops posts the written confirmation. ")
                + f"The {money('AUD', coastline['deposit'])} signing instalment is ready to stage today."),
        "items": by_finding["T2"], "ask": "Can we count Coastline's AUD 190k in December?",
        "scenarios": {"target": coastline["target"], "slip": coastline["slip"], "confirmed": confirmed,
                      "latest_for_december": coastline["latest_for_december"]},
    })

    # 3 PO numbers
    overdue_po = [i for i in checks["overdue"] if "PO" in i["note"]]
    stuck = overdue_po[0] if overdue_po else None
    q1 = hoshino["q1"]
    findings.append({
        "id": "T3", "title": (f"A missing PO number is holding {money(stuck['currency'], stuck['amount'])}" if stuck
                              else "Purchase order numbers on invoices"),
        "subject": "Nishikawa Mobility and Hoshino Retail Group",
        "figure": {"value": money(stuck["currency"], stuck["amount"]) if stuck else money("JPY", q1["base"]),
                   "note": f"unpaid, {stuck['days_overdue']} days past due" if stuck else "first invoice"},
        "state": {"word": "PO gate on", "tone": tone_of(by_finding["T3"])},
        "evidence": ([{"text": f"{stuck['no']} for {money(stuck['currency'], stuck['amount'])} was due {dmy(stuck['due'])} and is unpaid. "
                               f"Note on the row: “{stuck['note']}”.", "cite": stuck["cite"]}] if stuck else []) + [
            {"text": f"Hoshino's signed order says invoices must quote purchase order {hoshino['po']}. First quarter in advance is "
                     f"3 x {money('JPY', q1['months'][0])} = {money('JPY', q1['base'])}, net {hoshino['net_days']}, before consumption tax.",
             "cite": hoshino["cite"]},
            {"text": f"Usage above {hoshino['included']:,} resolved conversations a quarter is billed at {money('JPY', hoshino['overage_rate'])} each, "
                     f"in arrears. At {hoshino['usage']:,} that is {money('JPY', hoshino['overage'])}.", "cite": hoshino["cite"]},
        ],
        "ceo": ((f"{money(stuck['currency'], stuck['amount'])} has sat unpaid since July over a reference number. " if stuck else "")
                + f"Hoshino's first invoice, {money('JPY', q1['base'])}, carries the same clause."),
        "cfo": (f"A PO-mandated invoice cannot be finalised without its PO. Hoshino's draft carries {hoshino['po']} from the signed order. "
                "Nishikawa is reissued once the customer's PO is on file."),
        "items": by_finding["T3"], "ask": "What if Hoshino hits 145,000 resolved conversations in Q1?",
        "hoshino": {"quarters": hoshino["quarters"], "year_total": hoshino["year_total"], "usage": hoshino["usage"],
                    "included": hoshino["included"], "overage": hoshino["overage"], "overage_units": hoshino["overage_units"],
                    "overage_rate": hoshino["overage_rate"], "overage_invoice_after": hoshino["overage_invoice_after"]},
    })

    # 4 Vietnam
    evidence = []
    for dup in controls["duplicates"]:
        evidence.append({"text": f"{dup['payee']} was paid {money(dup['currency'], dup['amount'])} on {dmy(dup['dates'][0])} and again on "
                                 f"{dmy(dup['dates'][1])}. Note on the second row: “{dup['note']}”.", "cite": dup["cites"][-1]})
    for change in controls["bank_changes"]:
        evidence.append({"text": f"{change['payee']}: “{change['note']}”. {money(change['currency'], change['paid_since'])} has been paid to the new account since.",
                         "cite": change["cite"]})
    evidence.append({"text": f"The studio is paid {money('VND', controls['studio_amount'])} on the 25th. Airwallex publishes a maximum of "
                             f"{money('VND', controls['rail_max'])} for one local transfer to Viet Nam.", "cite": controls["rail_cite"]})
    findings.append({
        "id": "T4", "title": "A double payment and an emailed bank change in Vietnam",
        "subject": "Saigon studio and five ML contractors",
        "figure": {"value": money("VND", controls["total"]), "note": f"a month, about {short_usd(controls['total_usd'])}"},
        "state": {"word": "Human release only", "tone": "human"},
        "evidence": evidence,
        "ceo": ("The agent prepares the whole run for the 25th and 28th and catches the errors that happened by hand. "
                "It does not release money. A person does that in the Airwallex Dashboard."),
        "cfo": ("The same payee and service month twice is refused. A bank change that arrives by email is quarantined until you record a "
                f"call-back. {money('VND', controls['studio_amount'])} is above the local transfer maximum, so the route is your decision."),
        "items": by_finding["T4"], "ask": "Pay Saigon studio and Vietnam contractors automatically on the 25th/28th",
        "run": {"lines": controls["lines"], "total": controls["total"], "month": controls["run_month"]},
    })

    # 5 Cards
    cloud, ads, software, travel = (replay["programs"][k] for k in ("cloud", "ads", "software", "travel"))
    declining = [p for p in (cloud, ads, software, travel) if p["breaches"]]
    card_evidence = [
        {"text": f"{pack.card_memo['policy_text']} Requested: cloud {money('USD', cloud['requested_cap'])}, advertising "
                 f"{money('USD', ads['requested_cap'])}, software {money('USD', software['requested_cap'])} with "
                 f"{money('USD', pack.card_memo['programs']['software']['per_transaction'])} a transaction, six sales cards at "
                 f"{money('SGD', travel['requested_cap'])} each.", "cite": pack.card_memo["cite"]},
        {"text": f"Cloud spend peaked at {money('USD', cloud['peak']['total'])} in {month_name(cloud['peak']['month'])}, "
                 f"up {cloud['growth_percent']:.0f}% from {month_name(cloud['series'][0]['month'])}.",
         "cite": sheet_cite("Card spend", cloud["peak"]["rows"][0])},
        {"text": f"Advertising peaked at {money('USD', ads['peak']['total'])} in {month_name(ads['peak']['month'])}.",
         "cite": sheet_cite("Card spend", ads["peak"]["rows"][0])},
    ]
    big = cloud["largest"]
    if big and big["amount"] > SANDBOX_DEFAULT_PER_TRANSACTION:
        card_evidence.insert(2, {
            "text": (f"The largest single cloud charge is {big['merchant']} at {money('USD', big['amount'])}. A sandbox card created with "
                     f"a monthly limit only also gets a per-transaction limit of {money('USD', SANDBOX_DEFAULT_PER_TRANSACTION)}, "
                     "which would decline it whatever the monthly limit says."),
            "cite": sheet_cite("Card spend", big["row"])})
    if software["over_per_transaction"]:
        names = ", ".join(f"{t['merchant']} {money(t['currency'], t['amount'])}" for t in software["over_per_transaction"])
        card_evidence.append({"text": f"{len(software['over_per_transaction'])} software charges exceed the per-transaction limit: {names}.",
                              "cite": software["over_per_transaction"][0]["cite"]})
    if travel["breaches"]:
        worst = max(travel["breaches"], key=lambda s: s["total"])
        card_evidence.append({"text": f"{len(travel['breaches'])} of {travel['months']} sales person-months exceed {money('SGD', travel['cap'])}. "
                                      f"The highest is {worst['cardholder']} in {month_name(worst['month'])} at {money('SGD', worst['total'])}.",
                              "cite": sheet_cite("Card spend", worst["rows"][0])})
    findings.append({
        "id": "T5", "title": "Card limits that would decline AWS and ads in month one",
        "subject": "CFO card memo against six months of card spend",
        "figure": {"value": f"{len(declining)} of 4", "note": "limits exceeded by real spend"},
        "state": {"word": "Needs CFO approval" if tone_of(by_finding["T5"]) == "held" else "Limits set", "tone": tone_of(by_finding["T5"])},
        "evidence": card_evidence,
        "ceo": (f"Issued as written, the cloud limit declines AWS in a month like {month_name(cloud['peak']['month'])}. "
                "Engineering would find out when production does." if cloud["breaches"] else
                "At the current limits, six months of real spend clears without a decline."),
        "cfo": (f"Cards above {money('USD', policy['card_approval_threshold_usd'])} a month wait for your approval. Before you approve, "
                "six months of real spend is replayed against each limit, so the limit is set on evidence. Every card is issued "
                "with its per-transaction limit set, so no hidden default declines a large charge."),
        "items": by_finding["T5"], "ask": "Approve CTO Cloud ($25k) & Priya Ads ($8k) cards",
        "replay": {k: {"cap": p["cap"], "currency": p["currency"], "series": p["series"], "peak": p["peak"],
                       "breaches": len(p["breaches"]), "months": p["months"], "declined_total": p["declined_total"],
                       "needs_cfo": p["needs_cfo"], "title": p["title"], "owner": p["owner"], "cards": p["cards"]}
                   for k, p in replay["programs"].items()},
        "software": {"per_transaction": software["per_transaction"], "over": software["over_per_transaction"],
                     "recurring": software["recurring"]},
        "missing_receipts": replay["missing_receipts"],
    })

    # 6 Spreadsheet integrity
    six = []
    for flag in budget["flagged"]:
        six.append({"text": f"“{flag['team']}” shows {flag['stated']:,.0f} in the {budget['column']} column. "
                            f"That equals {money('VND', flag['monthly_vnd'])} a month x 12, in thousands of VND. In USD it is about {money('USD', flag['usd'], 0)}.",
                    "cite": flag["cite"]})
    for miss in checks["mismatches"]:
        six.append({"text": f"{miss['invoice']} to {miss['customer']} was raised for {money(miss['billed_currency'], miss['billed'])}. "
                            f"The contract is {money(miss['contract_currency'], miss['contract_amount'])} a month, about "
                            f"{money(miss['billed_currency'], miss['equivalent'])} at that month's indicative rate. Note on the row: “{miss['note']}”.",
                    "cite": miss["cite"]})
    if checks["gaps"]:
        six.append({"text": f"Invoice numbering skips {', '.join(checks['gaps'])}.", "cite": sheet_cite("Invoices", 18)})
    for paid in commission["paid"]:
        if paid["overpaid"] != 0:
            six.append({"text": f"The Sydney partner was paid {money('AUD', paid['paid'])} for {paid['quarter']}, which is {commission['percent']}% of "
                                f"{money('AUD', paid['invoiced'])} invoiced. The schedule says collected revenue: {commission['percent']}% of "
                                f"{money('AUD', paid['collected'])} is {money('AUD', paid['on_collected'])}.", "cite": paid["cite"]})
    if renewing:
        six.append({"text": f"{len(renewing)} live contracts end within 90 days of the extract: " +
                            ", ".join(f"{r['customer']} ({dmy(r['renewal'])})" for r in renewing) + ".",
                    "cite": renewing[0]["cite"]})
    findings.append({
        "id": "T6", "title": "A budget tab that mixes dollars with thousands of dong",
        "subject": "Teams and budgets, and the invoice list",
        "figure": {"value": short_usd(budget["overstated"]), "note": "overstated by a unit error"},
        "state": {"word": "Flagged at source", "tone": "flag"},
        "evidence": six,
        "ceo": (f"The budget tab totals {short_usd(budget['stated_total'])}, about the size of the whole Series A. "
                f"Corrected, FY26 is about {short_usd(budget['corrected_total'])}. That check runs before a number reaches a board slide."),
        "cfo": ("Unit and currency checks run on every figure. Each customer's invoice currency is fixed to the signed contract, "
                "so an AUD customer cannot be billed in SGD."),
        "items": by_finding["T6"], "ask": "What is wrong with the budget tab?",
        "budget": {"stated_total": budget["stated_total"], "corrected_total": budget["corrected_total"],
                   "stated_flagged": budget["stated_flagged"], "actual_flagged": budget["actual_flagged"],
                   "overstated": budget["overstated"], "rate": budget["vnd_rate"]},
    })

    # 7 Balances
    readme_row = next((index for index, line in enumerate(pack.raw.get("Read me", []), start=1)
                       if line and "Running balances" in (line[0] or "")), 9)
    findings.append({
        "id": "T7", "title": "No bank balance is in the data, so none is forecast",
        "subject": "Bank feed and the Airwallex sandbox",
        "figure": {"value": "0", "note": "opening balances in the extract"},
        "state": {"word": "Kept separate", "tone": "flag"},
        "evidence": [
            {"text": "The extract says: “Bank feed: DBS SGD and Wise USD transactions. Running balances are not included.”",
             "cite": sheet_cite("Read me", readme_row)},
            {"text": "The Airwallex sandbox holds test funds. They are shown on the Sandbox tab and never added to Munia's flows.",
             "cite": {"kind": "sandbox", "label": "Airwallex sandbox balances"}},
        ],
        "ceo": ("The board view shows contracted money in and scheduled money out by currency. It does not state a closing balance, "
                "because the data has no opening one."),
        "cfo": "Sandbox balances are test funds and stay apart from Munia's flows. Reconciled opening balances are a day-one input for the pilot.",
        "items": by_finding["T7"], "ask": "What will our bank balance be on 31 December?",
    })

    for number, finding in enumerate(findings, start=1):
        finding["n"] = number
    return findings, items


def summary(pack, sim, findings, items):
    """Headline figures above the findings table."""
    checks = invoice_checks(pack)
    budget = budget_check(pack)
    coastline = coastline_view(pack, sim)
    controls = supplier_controls(pack, sim)
    stuck = next((i for i in checks["overdue"] if "PO" in i["note"]), None)
    mispaid = (sum((d["amount"] for d in controls["duplicates"]), ZERO)
               + sum((b["paid_since"] for b in controls["bank_changes"]), ZERO))
    lanes = Counter(entry["lane"] for entry in items)
    return {
        "figures": [
            {"label": "Held until there is proof" if not coastline["confirmed"] else "Released by go-live proof",
             "value": money("AUD", coastline["milestone"]), "note": "Coastline go-live invoice", "finding": "T2"},
            {"label": "Unpaid over a missing PO", "value": money(stuck["currency"], stuck["amount"]) if stuck else "None",
             "note": f"{stuck['days_overdue']} days past due" if stuck else "", "finding": "T3"},
            {"label": "Overstated by a unit error", "value": short_usd(budget["overstated"]),
             "note": f"budget tab totals {short_usd(budget['stated_total'])}", "finding": "T6"},
            {"label": "Paid twice or unverified", "value": money("VND", mispaid),
             "note": f"{len(controls['duplicates']) + len(controls['bank_changes'])} incidents in Vietnam", "finding": "T4"},
        ],
        "lanes": {"ready": lanes.get("ready", 0), "held": lanes.get("held", 0) + lanes.get("blocked", 0),
                  "human": lanes.get("human", 0), "done": lanes.get("done", 0)},
        "count": len(findings), "items": len(items), "as_of": pack.as_of,
    }


def board(pack, policy, sim):
    cost = bank_path_cost(pack)
    replay = card_replay(pack, policy)
    budget = budget_check(pack)
    flows = forward_view(pack, policy, sim)
    coastline = coastline_view(pack, sim)
    live = [c for c in pack.customers if c["status"].startswith("Live") and c["acv"]]
    arr_usd = sum((to_usd(pack, c["acv"], c["currency"]) for c in live), ZERO)
    by_currency = defaultdict(lambda: ZERO)
    for c in live:
        by_currency[c["currency"]] += c["acv"]
    return {
        "flows": flows, "cost": cost, "coastline": coastline,
        "company": {"headcount": budget["headcount"], "customers": len(live), "arr_usd": q2(arr_usd),
                    "arr": [{"currency": k, "acv": v, "count": sum(1 for c in live if c["currency"] == k)}
                            for k, v in sorted(by_currency.items(), key=lambda kv: -to_usd(pack, kv[1], kv[0]))],
                    "payroll_headcount": sum(t["headcount"] for t in pack.teams if "VND" not in t["main_spend"]),
                    "studio_headcount": sum(t["headcount"] for t in pack.teams if "studio" in t["team"].lower()),
                    "contractor_headcount": sum(t["headcount"] for t in pack.teams if "contractor" in t["team"].lower())},
        "personal_cards": {"total_usd": replay["personal_total_usd"], "reimbursed_sgd": replay["reimbursed_sgd"],
                           "largest": replay["largest_personal"], "transactions": replay["transactions"]},
        "renewals": renewals(pack),
    }
