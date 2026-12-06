"""Read the fictional Munia data pack into plain records.

Nothing here interprets the data. Every record keeps the sheet row or PDF page it
came from so the engine can cite it. Amounts are Decimal, dates are datetime.date.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import re

from openpyxl import load_workbook
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PACK_DIR = ROOT / "materials" / "Munia_Data_Pack"
EXTRACT = "Munia_Labs_Finance_Extract.xlsx"
SCHEDULE = "Munia_Supplier_Payment_Schedule.xlsx"
PDFS = {
    "hoshino": "01_Hoshino_Retail_Group_Order_Form_SIGNED.pdf",
    "coastline": "02_Coastline_Health_Order_Form_SIGNED.pdf",
    "orchard": "03_Orchard_Cooperative_Quote_UNSIGNED.pdf",
    "cards": "04_Card_Requirements_from_Munia_CFO.pdf",
}
PDF_LABELS = {
    "hoshino": "Hoshino order form",
    "coastline": "Coastline order form",
    "orchard": "Orchard quote",
    "cards": "CFO card memo",
}


class PackError(Exception):
    """The data pack is missing or no longer matches the reviewed layout."""


def dec(value):
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def day(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def sheet_cite(sheet, row, file=EXTRACT):
    return {"kind": "sheet", "file": file, "sheet": sheet, "row": row, "label": f"{sheet}, row {row}"}


def pdf_cite(key, page=1):
    return {"kind": "pdf", "file": PDFS[key], "key": key, "page": page, "label": f"{PDF_LABELS[key]}, page {page}"}


@dataclass
class Pack:
    as_of: date
    readme: list
    running_balances_included: bool
    customers: list
    invoices: list
    bank: list
    supplier_payments: list
    card_spend: list
    teams: list
    fx: dict
    schedule: dict
    hoshino: dict
    coastline: dict
    orchard: dict
    card_memo: dict
    raw: dict = field(repr=False, default_factory=dict)

    def rate(self, currency, month):
        """Indicative units of currency per 1 USD for a YYYY-MM month in the extract."""
        if currency == "USD":
            return Decimal(1)
        return self.fx[month][currency]

    def average_rate(self, currency):
        if currency == "USD":
            return Decimal(1)
        values = [month[currency] for month in self.fx.values()]
        return sum(values) / len(values)

    def latest_month(self):
        return max(self.fx)

    def source_row(self, sheet, row):
        """Header and raw cell text for one row, for the evidence viewer."""
        rows = self.raw.get(sheet)
        if not rows or row < 2 or row > len(rows):
            return None
        return {"sheet": sheet, "row": row, "header": rows[0], "values": rows[row - 1]}


def _text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)


def _rows(book, name):
    sheet = book[name]
    out = []
    for index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
        out.append((index, row))
    return out


def _load_extract(path):
    book = load_workbook(path, data_only=True, read_only=True)
    raw = {}
    for name in book.sheetnames:
        raw[name] = [[_text(cell) for cell in row] for _, row in _rows(book, name)]

    readme = [row[0] for _, row in _rows(book, "Read me") if row and row[0]]
    joined = " ".join(readme)
    exported = re.search(r"Exported on (\d+ \w+ \d{4})", joined)
    if not exported:
        raise PackError("The extract no longer states its export date.")
    as_of = _date(exported.group(1))

    customers = []
    for index, r in _rows(book, "Customers")[1:]:
        if not r[0]:
            continue
        acv = dec(r[3]) if isinstance(r[3], (int, float)) else None
        customers.append({
            "row": index, "customer": r[0], "country": r[1], "currency": r[2], "acv": acv,
            "acv_text": _text(r[3]), "billing": r[4], "terms": int(r[5]) if r[5] is not None else None,
            "start": day(r[6]), "renewal": day(r[7]), "status": r[8]})

    invoices = []
    for index, r in _rows(book, "Invoices")[1:]:
        if not r[0]:
            continue
        invoices.append({
            "row": index, "no": r[0], "customer": r[1], "issued": day(r[2]), "due": day(r[3]),
            "currency": r[4], "amount": dec(r[5]), "paid_on": day(r[6]), "received": dec(r[7]),
            "note": r[8] or ""})

    bank = []
    for index, r in _rows(book, "Bank feed")[1:]:
        if not r[0]:
            continue
        bank.append({"row": index, "date": day(r[0]), "account": r[1], "description": r[2],
                     "currency": r[3], "amount": dec(r[4])})

    supplier = []
    for index, r in _rows(book, "Supplier payments")[1:]:
        if not r[0]:
            continue
        supplier.append({
            "row": index, "payee": r[0], "country": r[1], "currency": r[2], "amount": dec(r[3]),
            "paid_on": day(r[4]), "paid_from": r[5], "usd": dec(r[6]), "fee_usd": dec(r[7]),
            "vnd_rate": dec(r[8]), "note": r[9] or ""})

    cards = []
    for index, r in _rows(book, "Card spend")[1:]:
        if not r[0]:
            continue
        cards.append({
            "row": index, "date": day(r[0]), "cardholder": r[1], "role": r[2], "merchant": r[3],
            "category": r[4], "currency": r[5], "amount": dec(r[6]), "receipt": r[7] == "Y",
            "note": r[8] or ""})

    teams = []
    for index, r in _rows(book, "Teams and budgets")[1:]:
        if not r[0]:
            continue
        teams.append({"row": index, "team": r[0], "owner": r[1], "location": r[2],
                      "headcount": int(r[3]), "budget": dec(r[4]), "main_spend": r[5] or ""})

    fx = {}
    for _, r in _rows(book, "FX rates")[1:]:
        if not r[0]:
            continue
        fx[str(r[0])] = {"SGD": dec(r[1]), "JPY": dec(r[2]), "AUD": dec(r[3]), "VND": dec(r[4])}
    book.close()
    return {
        "as_of": as_of, "readme": readme,
        "running_balances_included": "Running balances are not included" not in joined,
        "customers": customers, "invoices": invoices, "bank": bank, "supplier_payments": supplier,
        "card_spend": cards, "teams": teams, "fx": fx, "raw": raw}


def _money(text):
    return Decimal(text.replace(",", ""))


def _load_schedule(path):
    book = load_workbook(path, data_only=True, read_only=True)
    sheet = book[book.sheetnames[0]]
    rows = [(i, r) for i, r in enumerate(sheet.iter_rows(values_only=True), start=1) if r and r[0]]
    book.close()
    title = sheet.title
    out = {"sheet": title, "rows": []}
    for index, r in rows:
        if index < 4:
            continue
        payee, country, currency, amount, timing, via = [str(c) if c is not None else "" for c in (r + (None,) * 6)[:6]]
        item = {"row": index, "payee": payee, "country": country, "currency": currency,
                "amount_text": amount, "timing": timing, "via": via,
                "cite": sheet_cite(title, index, SCHEDULE)}
        fixed = re.fullmatch(r"[A-Z]{3} ([\d,]+) per (month|quarter)", amount)
        band = re.fullmatch(r"[A-Z]{3} ([\d,]+) to ([\d,]+) each per month", amount)
        share = re.match(r"(\d+)% of collected ([A-Z]{3}) revenue", amount)
        if fixed:
            item.update(amount=_money(fixed.group(1)), per=fixed.group(2))
        elif band:
            item.update(amount_low=_money(band.group(1)), amount_high=_money(band.group(2)), per="month")
        elif share:
            item.update(percent=Decimal(share.group(1)), basis="collected", per="quarter")
        day_of_month = re.match(r"(\d+)(?:st|nd|rd|th) of each month", timing)
        if day_of_month:
            item["day"] = int(day_of_month.group(1))
        within = re.match(r"Within (\d+) days of quarter end", timing)
        if within:
            item["within_days"] = int(within.group(1))
        out["rows"].append(item)

    def find(word):
        for item in out["rows"]:
            if word in item["payee"]:
                return item
        raise PackError(f"The supplier schedule no longer lists {word}.")

    out.update(studio=find("studio"), contractors=find("contractors"), legal=find("legal"),
               partner=find("channel partner"))
    return out


def _page(path, number=1):
    return " ".join(PdfReader(path).pages[number - 1].extract_text().split())


def _capture(page, pattern, what):
    match = re.search(pattern, page)
    if not match:
        raise PackError(f"A reviewed term is missing from the source document: {what}.")
    return match


def _date(text):
    for pattern in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise PackError(f"Unreadable date in a source document: {text}")


def _load_hoshino(path):
    page = _page(path)
    term = _capture(page, r"from (\d+ \w+ \d{4}) to (\d+ \w+ \d{4})", "subscription term")
    ramp = []
    for m in re.finditer(r"Months (\d+) to (\d+) \((\d+ \w+ \d{4}) to (\d+ \w+ \d{4})\) ([\d,]+)", page):
        ramp.append({"from_month": int(m.group(1)), "to_month": int(m.group(2)),
                     "start": _date(m.group(3)), "end": _date(m.group(4)), "monthly_fee": _money(m.group(5))})
    if not ramp:
        raise PackError("The Hoshino fee ramp could not be read.")
    party = _capture(page, r"Customer (.+?), (\d.+?) \(Accounts payable: (\S+?)\)", "customer block")
    return {
        "reference": _capture(page, r"Reference (MN-OF-[\d-]+)", "reference").group(1),
        "customer": party.group(1), "address": party.group(2), "ap_email": party.group(3),
        "effective": _date(_capture(page, r"Effective date (\d+ \w+ \d{4})", "effective date").group(1)),
        "term_start": _date(term.group(1)), "term_end": _date(term.group(2)),
        "currency": _capture(page, r"\((JPY)\)", "currency").group(1),
        "included_per_quarter": int(_money(_capture(page, r"Included volume ([\d,]+) resolved conversations per quarter", "included volume").group(1))),
        "overage_rate": _money(_capture(page, r"Overage JPY ([\d,]+) per resolved conversation", "overage rate").group(1)),
        "overage_timing": "quarterly in arrears" if "invoiced quarterly in arrears" in page else "",
        "tax_exclusive": "exclusive of Japanese consumption tax" in page,
        "ramp": ramp,
        "billing": "Quarterly in advance" if "Quarterly in advance" in page else "",
        "net_days": int(_capture(page, r"Net (\d+) days from invoice date", "payment terms").group(1)),
        "po": _capture(page, r"purchase order number ([A-Z0-9-]+)", "purchase order").group(1),
        "signed": page.count("Signature: [signed]") >= 2 and "Order Form (signed)" in page,
        "signatory": _capture(page, r"Name: Authorised signatory Name: (.+?) Title", "signatory").group(1),
        "cite": pdf_cite("hoshino"),
    }


def _load_coastline(path):
    page = _page(path)
    required = ("confirms in writing", "live in production", "Australian dollars (AUD)",
                "exclusive of GST", "Annually in advance")
    if any(term not in page for term in required):
        raise PackError("The Coastline order no longer matches the reviewed billing terms.")
    return {
        "reference": _capture(page, r"Reference (MN-OF-[\d-]+)", "reference").group(1),
        "customer": _capture(page, r"Ltd\. and (.*?) \| Reference", "customer").group(1),
        "address": _capture(page, r"Customer Coastline Health Pty Ltd, (.+?) \(ABN", "address").group(1),
        "email": _capture(page, r"Customer contact for invoices (\S+)", "invoice contact").group(1),
        "effective": _date(_capture(page, r"Effective date (\d+ \w+ \d{4})", "effective date").group(1)),
        "target": _date(_capture(page, r"Target: (\d+ \w+ \d{4})", "target go-live").group(1)),
        "golive_definition": _capture(page, r"Go-Live Date (The date .+? production)\.", "go-live definition").group(1),
        "currency": "AUD",
        "tax_exclusive": True,
        "net_days": int(_capture(page, r"Net (\d+) days from invoice date", "payment terms").group(1)),
        "subscription": _money(_capture(page, r"Platform subscription fee ([\d,]+)", "subscription fee").group(1)),
        "implementation": _money(_capture(page, r"Implementation fee \(one-off\) ([\d,]+)", "implementation fee").group(1)),
        "on_signing": _money(_capture(page, r"\(AUD ([\d,]+)\) on the Effective Date", "signing instalment").group(1)),
        "on_golive": _money(_capture(page, r"\(AUD ([\d,]+)\) on the Go-Live Date", "go-live instalment").group(1)),
        "signed": page.count("Signature: [signed]") >= 2 and "Order Form (signed)" in page,
        "signatory": _capture(page, r"Name: Authorised signatory Name: (.+?) Title", "signatory").group(1),
        "cite": pdf_cite("coastline"),
    }


def _load_orchard(path):
    page = _page(path)
    party = _capture(page, r"Prepared for (.+?) \((\S+@\S+?)\)", "prepared for")
    name, _, address = party.group(1).partition(", ")
    return {
        "reference": _capture(page, r"Quote (MN-Q-[\d-]+)", "quote number").group(1),
        "customer": name, "address": address, "email": party.group(2),
        "issued": _date(_capture(page, r"Issued (\d+ \w+ \d{4})", "issue date").group(1)),
        "valid_until": _date(_capture(page, r"Valid until (\d+ \w+ \d{4})", "validity").group(1)),
        "status_line": _capture(page, r"STATUS: (.+?)\. This is not", "status line").group(1),
        "currency": "SGD",
        "monthly_fee": _money(_capture(page, r"Monthly fee SGD ([\d,]+)", "monthly fee").group(1)),
        "net_days": int(_capture(page, r"Net (\d+) days from invoice date", "payment terms").group(1)),
        "signed": page.count("Signature: [signed]") >= 2,
        "blank_signatures": page.count("Signature: ____"),
        "cite": pdf_cite("orchard"),
    }


def _load_card_memo(path):
    page = _page(path)
    cloud = _capture(page, r"Cloud infrastructure (\w+) One virtual card, ([A-Z]{3}) ([\d,]+) monthly limit", "cloud card")
    ads = _capture(page, r"Advertising (.+?) One virtual card, ([A-Z]{3}) ([\d,]+) monthly limit", "advertising card")
    software = _capture(page, r"Software tools (\w+) One shared virtual card, ([A-Z]{3}) ([\d,]+) monthly limit, [A-Z]{3} ([\d,]+) per transaction", "software card")
    travel = _capture(page, r"Sales travel (\w+) sales staff \w+ cards, ([A-Z]{3}) ([\d,]+) monthly each", "sales travel cards")
    policy = _capture(page, r"Policy: (any card above ([A-Z]{3}) ([\d,]+) monthly needs my approval before it is issued)\.", "approval policy")
    counts = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5, "Six": 6, "Seven": 7, "Eight": 8}
    return {
        "date": _date(_capture(page, r"Date (\d+ \w+ \d{4})", "memo date").group(1)),
        "programs": {
            "cloud": {"purpose": "Cloud infrastructure", "owner": cloud.group(1), "currency": cloud.group(2),
                      "monthly": _money(cloud.group(3)), "cards": 1},
            "ads": {"purpose": "Advertising", "owner": ads.group(1), "currency": ads.group(2),
                    "monthly": _money(ads.group(3)), "cards": 1},
            "software": {"purpose": "Software tools", "owner": software.group(1), "currency": software.group(2),
                         "monthly": _money(software.group(3)), "per_transaction": _money(software.group(4)),
                         "cards": 1, "shared": True},
            "travel": {"purpose": "Sales travel", "owner": "Sales staff", "currency": travel.group(2),
                       "monthly": _money(travel.group(3)), "cards": counts.get(travel.group(1), 6)},
        },
        "approval_currency": policy.group(2), "approval_threshold": _money(policy.group(3)),
        "policy_text": policy.group(1)[0].upper() + policy.group(1)[1:] + ".",
        "cite": pdf_cite("cards"),
    }


def load(folder=PACK_DIR):
    folder = Path(folder)
    missing = [name for name in (EXTRACT, SCHEDULE, *PDFS.values()) if not (folder / name).exists()]
    if missing:
        raise PackError("Data pack files are missing: " + ", ".join(missing))
    extract = _load_extract(folder / EXTRACT)
    return Pack(
        schedule=_load_schedule(folder / SCHEDULE),
        hoshino=_load_hoshino(folder / PDFS["hoshino"]),
        coastline=_load_coastline(folder / PDFS["coastline"]),
        orchard=_load_orchard(folder / PDFS["orchard"]),
        card_memo=_load_card_memo(folder / PDFS["cards"]),
        **extract)
