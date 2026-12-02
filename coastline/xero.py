"""One fictional sales invoice in a provider-verified Xero Demo Company."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen
from uuid import UUID

from scenario import Problem, now


API = "https://api.xero.com/api.xro/2.0"
TOKEN = "https://identity.xero.com/connect/token"
CALLBACK = "http://localhost:8765/xero/callback"
SCOPES = "offline_access accounting.invoices accounting.contacts accounting.settings.read"


def protect(data, *, decrypt=False):
    """Windows ties the encrypted session to the signed-in OS user."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = Blob()
    library = ctypes.windll.crypt32
    operation = library.CryptUnprotectData if decrypt else library.CryptProtectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise Problem("Windows could not unlock the Xero session. Reconnect the Demo Company.", 503)
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def request_json(url, *, method="GET", data=None, headers=None, form=False):
    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    payload = None
    if data is not None:
        request_headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        payload = (urlencode(data) if form else json.dumps(data)).encode()
    try:
        with urlopen(Request(url, payload, request_headers, method=method), timeout=18) as response:
            return json.load(response)
    except HTTPError as error:
        messages = {
            400: "Xero declined the draft or connection details. Check the Demo Company, AUD currency and invoice settings.",
            401: "The Xero authorization expired. Reconnect the Demo Company.",
            403: "Xero requires invoice, contact and organisation access in the Demo Company.",
            429: "Xero is rate limiting requests. Wait briefly and retry the same change.",
        }
        raise Problem(messages.get(error.code, "Xero could not complete the request. Retry the same change."), 502) from None
    except (OSError, URLError, ValueError):
        raise Problem("Xero could not be reached or verified. Retry the same change.", 502) from None


def api_date(row, field):
    value = str(row.get(field + "String") or row.get(field) or "")
    if re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return value[:10]
    match = re.search(r"/Date\((-?\d+)", value)
    if match:
        return datetime.fromtimestamp(int(match[1]) / 1000, timezone.utc).date().isoformat()
    return ""


def one_invoice(response):
    rows = response.get("Invoices", [])
    if len(rows) != 1 or rows[0].get("HasErrors") or rows[0].get("ValidationErrors"):
        raise Problem("Xero did not return a valid invoice. The forecast is waiting for verification.", 502)
    return rows[0]


class Xero:
    def __init__(self, folder):
        self.path = Path(folder) / "xero.session"
        self.client_file = Path(folder) / "xero-client-id.txt"
        self.client = os.getenv("COASTLINE_XERO_CLIENT_ID", "")
        if not self.client and self.client_file.exists():
            self.client = self.client_file.read_text().strip()
        self.session = {}
        self.restore_error = ""
        if self.path.exists() and os.name == "nt":
            try:
                self.session = json.loads(protect(self.path.read_bytes(), decrypt=True))
            except (Problem, ValueError, OSError):
                self.restore_error = "The saved Xero session needs reconnecting."
        self.challenge = None
        self.lock = threading.RLock()

    def save(self):
        if os.name == "nt":
            tmp = self.path.with_suffix(".new")
            tmp.write_bytes(protect(json.dumps(self.session).encode()))
            tmp.replace(self.path)

    def public(self):
        return {"connected": bool(self.session.get("tenant")), "org": self.session.get("name"),
                "clientConfigured": bool(self.client), "warning": self.restore_error, "callback": CALLBACK}

    def begin(self, client):
        client = client or self.client
        if not isinstance(client, str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,128}", client):
            raise Problem("Enter the public client ID of your Xero desktop (PKCE) app.")
        verifier = secrets.token_urlsafe(54)
        state = secrets.token_urlsafe(32)
        self.challenge = (state, verifier, time.monotonic(), client)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = dict(response_type="code", client_id=client, redirect_uri=CALLBACK, scope=SCOPES,
                      state=state, code_challenge=challenge, code_challenge_method="S256")
        return "https://login.xero.com/identity/connect/authorize?" + urlencode(params)

    def complete(self, state, code):
        handshake = self.challenge
        if not handshake or not secrets.compare_digest(handshake[0], state) or time.monotonic()-handshake[2] > 480:
            raise Problem("This Xero connection request has expired. Start a new one.")
        self.challenge = None
        values = request_json(TOKEN, method="POST", form=True, data={
            "grant_type": "authorization_code", "code": code, "code_verifier": handshake[1],
            "client_id": handshake[3], "redirect_uri": CALLBACK})
        headers = {"Authorization": "Bearer " + values["access_token"]}
        connections = request_json("https://api.xero.com/connections", headers=headers)
        demos = []
        for connection in connections:
            if connection.get("tenantType") != "ORGANISATION":
                continue
            tenant = connection["tenantId"]
            metadata = request_json(API + "/Organisation", headers={**headers, "Xero-tenant-id": tenant})
            for org in metadata.get("Organisations", []):
                if org.get("IsDemoCompany") is True and org.get("OrganisationID", "").lower() == tenant.lower():
                    demos.append(org)
        if len(demos) > 1:
            demos = [org for org in demos if org.get("BaseCurrency") == "AUD"]
        if len(demos) != 1:
            raise Problem("Connect one Xero Demo Company. An Australian Demo Company has AUD as its base currency.")
        org = demos[0]
        previous = self.session.get("tenant")
        if previous and previous.lower() != org["OrganisationID"].lower():
            raise Problem("Reconnect the same Demo Company used for this rehearsal.")
        self.client = handshake[3]
        self.client_file.write_text(self.client)
        self.session = {"tenant": org["OrganisationID"], "name": org["Name"], "client": self.client,
                        "access": values["access_token"], "refresh": values["refresh_token"],
                        "expires": time.time()+values.get("expires_in", 1800)}
        self.restore_error = ""
        self.save()

    def api(self, route, *, method="GET", data=None, key=None):
        if not self.session.get("tenant"):
            raise Problem("Connect a Xero Demo Company to create a provider draft.", 409)
        if self.session["expires"] < time.time()+60:
            values = request_json(TOKEN, method="POST", form=True, data={"grant_type": "refresh_token",
                "client_id": self.session["client"], "refresh_token": self.session["refresh"]})
            self.session.update(access=values["access_token"], refresh=values["refresh_token"],
                                expires=time.time()+values.get("expires_in", 1800))
            self.save()
        headers = {"Authorization": "Bearer " + self.session["access"], "Xero-tenant-id": self.session["tenant"]}
        if key:
            headers["Idempotency-Key"] = key
        return request_json(API + route, method=method, data=data, headers=headers)

    def verify_company(self):
        rows = self.api("/Organisation").get("Organisations", [])
        if (len(rows) != 1 or rows[0].get("IsDemoCompany") is not True or
                rows[0].get("OrganisationID", "").lower() != self.session["tenant"].lower()):
            raise Problem("Xero has not verified this organisation as a Demo Company. Writes are held.", 409)
        if rows[0].get("BaseCurrency") != "AUD":
            if not any(x.get("Code") == "AUD" for x in self.api("/Currencies").get("Currencies", [])):
                raise Problem("Enable AUD in this Xero Demo Company or connect an Australian Demo Company.", 409)
        return rows[0]

    def contact(self, name, key):
        query = urlencode({"where": 'Name=="' + name + '"'})
        rows = self.api("/Contacts?" + query).get("Contacts", [])
        if not rows:
            rows = self.api("/Contacts", method="PUT", key=key+"-contact",
                            data={"Contacts": [{"Name": name}]}).get("Contacts", [])
        if len(rows) != 1 or rows[0].get("Name") != name or not rows[0].get("ContactID"):
            raise Problem("Xero did not verify the fictional Coastline contact.", 409)
        return rows[0]["ContactID"]

    @staticmethod
    def check_invoice(row, proposal):
        if (row.get("Status") != "DRAFT" or row.get("Type") != "ACCREC" or
                row.get("InvoiceNumber") != proposal["number"] or row.get("CurrencyCode") != "AUD" or
                row.get("Reference") != proposal["reference"] or
                row.get("Contact", {}).get("Name") != proposal["customer"]):
            raise Problem("The Xero record is no longer the expected Coastline draft. It needs review.", 409)
        expected = [(r["description"], Decimal(r["amount"])) for r in proposal["lines"]]
        received = [(r.get("Description"), Decimal(str(r.get("LineAmount", -1)))) for r in row.get("LineItems", [])]
        if received != expected or Decimal(str(row.get("SubTotal", -1))) != proposal["subtotal"]:
            raise Problem("Xero line items differ from the signed order. Review the draft before changing its dates.", 409)

    def sync(self, proposal, event_key, known_id=None):
        org = self.verify_company()
        found = self.api("/Invoices?" + urlencode({"InvoiceNumbers": proposal["number"]})).get("Invoices", [])
        if len(found) > 1 or (known_id and not found):
            raise Problem("The previously linked Xero draft could not be uniquely matched.", 409)
        previous = None
        if found:
            invoice_id = str(UUID(found[0]["InvoiceID"]))
            if known_id and invoice_id != known_id:
                raise Problem("The linked Xero invoice ID has changed. Review the draft.", 409)
            previous = one_invoice(self.api("/Invoices/"+invoice_id))
            self.check_invoice(previous, proposal)
        if not previous or (api_date(previous, "Date"), api_date(previous, "DueDate")) != (proposal["date"], proposal["due"]):
            lines = []
            for i, line in enumerate(proposal["lines"]):
                item = {"Description": line["description"], "Quantity": 1, "UnitAmount": line["amount"]}
                if previous:
                    old = previous["LineItems"][i]
                    item.update({k: old[k] for k in ("LineItemID", "AccountCode", "TaxType") if old.get(k)})
                lines.append(item)
            contact = previous["Contact"]["ContactID"] if previous else self.contact(proposal["customer"], event_key)
            payload = {"Type": "ACCREC", "Status": "DRAFT", "InvoiceNumber": proposal["number"],
                       "Reference": proposal["reference"], "Contact": {"ContactID": contact},
                       "Date": proposal["date"], "DueDate": proposal["due"], "CurrencyCode": "AUD",
                       "LineAmountTypes": "Exclusive", "LineItems": lines}
            if previous:
                payload["InvoiceID"] = invoice_id
            result = self.api("/Invoices/"+invoice_id if previous else "/Invoices",
                              method="POST" if previous else "PUT", key=event_key, data={"Invoices": [payload]})
            saved = one_invoice(result)
            saved_id = str(UUID(saved["InvoiceID"]))
            if previous and saved_id != invoice_id:
                raise Problem("Xero returned an unexpected invoice ID.", 502)
            invoice_id = saved_id
        receipt = one_invoice(self.api("/Invoices/" + invoice_id))
        self.check_invoice(receipt, proposal)
        if str(UUID(receipt["InvoiceID"])) != invoice_id or (api_date(receipt, "Date"), api_date(receipt, "DueDate")) != (proposal["date"], proposal["due"]):
            raise Problem("The Xero read-back dates did not match. The forecast is waiting for verification.", 502)
        path = "/AccountsReceivable/Edit.aspx?InvoiceID=" + invoice_id
        url = "https://go.xero.com" + path
        if org.get("ShortCode"):
            url = "https://go.xero.com/organisationlogin/default.aspx?" + urlencode({"shortcode": org["ShortCode"], "redirecturl": path})
        return {"id": invoice_id, "number": receipt["InvoiceNumber"], "date": proposal["date"],
                "due": proposal["due"], "subtotal": proposal["subtotal"], "checkedAt": now(), "url": url,
                "tenant": self.session["tenant"], "organisation": org["Name"]}
