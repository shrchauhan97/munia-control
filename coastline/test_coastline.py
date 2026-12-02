from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scenario import Contract, Problem
from server import Demo
from xero import Xero, api_date


TERMS = Contract("MN-OF-2026-0421", "Coastline Health Pty Ltd", date(2026, 9, 29),
                 date(2026, 11, 30), 14, 180000, 10000, 10000, "fixture")
TENANT = "00000000-0000-4000-b000-000000000001"
INVOICE_ID = "00000000-0000-4000-b000-000000000002"


class AccountingFixture(Xero):
    """Exercise the actual adapter against the Xero response contract, without a provider credential."""
    def __init__(self, folder):
        super().__init__(folder)
        self.session = {"tenant": TENANT, "name": "Test Demo Company"}
        self.org = {"OrganisationID": TENANT, "IsDemoCompany": True, "BaseCurrency": "AUD", "Name": "Test Demo Company"}
        self.row = None
        self.writes = []
        self.lose_response = False
        self.wrong_readback = False

    def api(self, route, *, method="GET", data=None, key=None):
        if method == "GET":
            if route == "/Organisation":
                return {"Organisations": [self.org]}
            if route.startswith("/Contacts?"):
                return {"Contacts": [{"Name": TERMS.customer, "ContactID": "fixture-contact"}]}
            if route.startswith("/Invoices?"):
                return {"Invoices": [{"InvoiceID": INVOICE_ID}] if self.row else []}
            if route == "/Invoices/" + INVOICE_ID:
                out = deepcopy(self.row)
                if self.wrong_readback:
                    out["DueDate"] = "2026-12-15"
                return {"Invoices": [out]}
        if method in ("POST", "PUT") and route.startswith("/Invoices"):
            self.writes.append((method, route, key))
            self.row = deepcopy(data["Invoices"][0])
            self.row.update(InvoiceID=INVOICE_ID, SubTotal=190000)
            self.row["Contact"]["Name"] = TERMS.customer
            for i, line in enumerate(self.row["LineItems"]):
                line.update(LineItemID=str(i), LineAmount=line["UnitAmount"])
            if self.lose_response:
                self.lose_response = False
                raise Problem("Response interrupted", 502)
            return {"Invoices": [deepcopy(self.row)]}
        raise AssertionError(route)


class CoastlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.provider = AccountingFixture(self.folder)
        self.app = Demo(self.folder, TERMS, self.provider)

    def change(self, day):
        return self.app.change({"date": day, "revision": self.app.state()["revision"]})

    def test_local_cutoff_and_input_dates(self):
        for confirmed, due, december in [
            ("2026-11-30", "2026-12-14", 190000), ("2026-12-17", "2026-12-31", 190000),
            ("2026-12-18", "2027-01-01", 0), ("2026-12-21", "2027-01-04", 0),
            ("2028-02-15", "2028-02-29", 0)]:
            result = TERMS.project(confirmed)
            self.assertEqual((result["due"], result["december"], result["subtotal"]), (due, december, 190000))
        for value in ["2026-02-30", "", "2026-09-28", "20261221", True, "9999-12-31"]:
            with self.assertRaises(Problem):
                TERMS.project(value)

    def test_same_provider_draft_changes_dates_and_forecast(self):
        base = self.change("2026-11-30")
        delayed = self.change("2026-12-21")
        self.assertEqual(base["receipt"]["id"], delayed["receipt"]["id"])
        self.assertEqual(base["proposal"]["december"], 190000)
        self.assertEqual(delayed["proposal"]["december"], 0)
        self.assertEqual(delayed["receipt"]["due"], "2027-01-04")
        self.assertEqual(len(self.provider.row["LineItems"]), 2)
        self.assertEqual([x[0] for x in self.provider.writes], ["PUT", "POST"])
        self.assertEqual(self.change("2026-12-21")["revision"], delayed["revision"])
        with self.assertRaisesRegex(Problem, "another window"):
            self.app.change({"date":"2026-11-30", "revision":base["revision"]})

    def test_lost_write_response_recovers_same_invoice_after_restart(self):
        self.provider.lose_response = True
        with self.assertRaises(Problem):
            self.change("2026-12-21")
        self.assertEqual(self.app.state()["proposal"]["december"], 190000)
        self.app = Demo(self.folder, TERMS, self.provider)
        self.assertEqual(self.app.state()["pending"]["date"], "2026-12-21")
        with self.assertRaisesRegex(Problem, "pending"):
            self.change("2026-12-03")
        self.assertEqual(self.change("2026-12-21")["receipt"]["id"], INVOICE_ID)
        self.assertIsNone(self.app.state()["pending"])
        self.assertEqual(len(self.provider.writes), 1)

    def test_readback_mismatch_keeps_both_panels_on_prior_revision(self):
        self.provider.wrong_readback = True
        with self.assertRaisesRegex(Problem, "read-back"):
            self.change("2026-12-21")
        self.assertEqual(self.app.state()["revision"], 1)
        self.assertIsNone(self.app.state()["receipt"])
        self.assertEqual(self.app.state()["proposal"]["due"], "2026-12-14")

    def test_reject_live_company_and_non_draft(self):
        self.provider.org["IsDemoCompany"] = False
        with self.assertRaisesRegex(Problem, "Demo Company"):
            self.change("2026-12-21")
        self.assertFalse(self.provider.writes)
        self.provider.org["IsDemoCompany"] = True
        self.change("2026-12-21")
        self.provider.row["Status"] = "AUTHORISED"
        with self.assertRaisesRegex(Problem, "expected Coastline draft"):
            self.change("2026-11-30")
        self.assertEqual(len(self.provider.writes), 1)

    def test_disconnected_provider_never_silently_replaces_receipt(self):
        self.change("2026-11-30")
        self.provider.session = {}
        with self.assertRaisesRegex(Problem, "Reconnect"):
            self.change("2026-12-21")
        self.assertEqual(self.app.state()["receipt"]["id"], INVOICE_ID)

    def test_provider_dates(self):
        self.assertEqual(api_date({"Date":"/Date(0+0000)/"}, "Date"), "1970-01-01")
        self.assertEqual(api_date({"DueDateString":"2027-01-04T00:00:00"}, "DueDate"), "2027-01-04")
