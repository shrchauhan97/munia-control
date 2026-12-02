from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import re

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[1]
ORDER = ROOT / "materials/Munia_Data_Pack/02_Coastline_Health_Order_Form_SIGNED.pdf"
MONTH = "2026-12"
INVOICE_NUMBER = "MUNIA-DEMO-COASTLINE-0421"
LABELS = ("Annual platform subscription", "Implementation balance at go-live")


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Contract:
    reference: str
    customer: str
    effective: date
    target: date
    net: int
    subscription: int
    implementation: int
    signing: int
    digest: str

    @classmethod
    def read(cls, path=ORDER):
        page = " ".join(PdfReader(path).pages[0].extract_text().split())

        def capture(pattern):
            match = re.search(pattern, page)
            if not match:
                raise ValueError("Review the signed Coastline order. A required term has changed.")
            return match.group(1)

        def money(pattern):
            return int(capture(pattern).replace(",", ""))

        def day(pattern):
            return datetime.strptime(capture(pattern), "%d %B %Y").date()

        required = ("Order Form (signed)", "confirms in writing", "live in production",
                    "Australian dollars (AUD)", "exclusive of GST", "Annually in advance")
        if any(term not in page for term in required):
            raise ValueError("The source order no longer matches the reviewed billing terms.")
        return cls(
            capture(r"Reference (MN-OF-[\d-]+)"),
            capture(r"Ltd\. and (.*?) \| Reference"),
            day(r"Effective date (\d+ \w+ \d{4})"),
            day(r"Target: (\d+ \w+ \d{4})"),
            int(capture(r"Net (\d+) days from invoice date")),
            money(r"Platform subscription fee ([\d,]+)"),
            money(r"\(AUD ([\d,]+)\) on the Go-Live Date"),
            money(r"\(AUD ([\d,]+)\) on the Effective Date"),
            sha256(path.read_bytes()).hexdigest(),
        )

    def project(self, value):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise Problem("Choose a complete go-live date.")
        try:
            confirmed = date.fromisoformat(value)
            due = confirmed + timedelta(days=self.net)
        except (ValueError, OverflowError):
            raise Problem("Choose a valid date with room for the payment term.") from None
        if confirmed < self.effective:
            raise Problem("Confirmation must be on or after the contract’s effective date.")
        amounts = (self.subscription, self.implementation)
        subtotal = sum(amounts)
        window = due.strftime("%Y-%m")
        return {
            "date": value, "due": due.isoformat(), "month": window, "net": self.net,
            "currency": "AUD", "customer": self.customer, "reference": self.reference,
            "number": INVOICE_NUMBER, "subtotal": subtotal,
            "december": subtotal if window == MONTH else 0,
            "lines": [{"description": label, "amount": amount} for label, amount in zip(LABELS, amounts)],
        }
