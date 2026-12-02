import argparse
from contextlib import contextmanager
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
import subprocess
import threading
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from scenario import Contract, ORDER, ROOT, Problem, now
from xero import Xero


ASSETS = Path(__file__).with_name("web")
STORE = ROOT / ".local/coastline-demo"
STATIC = {"/": ("index.html", "text/html"), "/demo.css": ("demo.css", "text/css"),
          "/demo.js": ("demo.js", "text/javascript")}


class Demo:
    def __init__(self, folder=STORE, contract=None, xero=None):
        folder.mkdir(parents=True, exist_ok=True)
        self.db = folder / "events.sqlite3"
        self.lock = threading.RLock()
        self.balance_lock = threading.Lock()
        self.contract = contract or Contract.read()
        self.xero = xero or Xero(folder)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    revision INTEGER PRIMARY KEY, confirmed TEXT NOT NULL,
                    created TEXT NOT NULL, source TEXT NOT NULL, receipt TEXT);
            """)
            db.execute("INSERT OR IGNORE INTO events VALUES (1, ?, ?, 'preview', NULL)",
                       (self.contract.target.isoformat(), now()))

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def setting(db, name):
        row = db.execute("SELECT data FROM settings WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def put(db, name, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, json.dumps(value)))

    def state(self):
        with self.connection() as db:
            events = db.execute("SELECT * FROM events ORDER BY revision DESC LIMIT 6").fetchall()
            pending = self.setting(db, "pending")
            balances = self.setting(db, "sandbox")
        latest = events[0]
        return {
            "proposal": self.contract.project(latest["confirmed"]), "revision": latest["revision"],
            "target": self.contract.target.isoformat(), "effective": self.contract.effective.isoformat(),
            "signing": self.contract.signing, "sourceHash": self.contract.digest,
            "history": [{"revision": row["revision"], "date": row["confirmed"], "at": row["created"],
                         "source": row["source"]} for row in events],
            "receipt": json.loads(latest["receipt"]) if latest["receipt"] else None,
            "xero": self.xero.public(), "sandbox": balances,
            "pending": {"date": pending["date"], "message": pending.get("message")} if pending else None,
        }

    def change(self, body):
        proposal = self.contract.project(body.get("date"))
        with self.lock:
            with self.connection() as db:
                latest = db.execute("SELECT * FROM events ORDER BY revision DESC LIMIT 1").fetchone()
                if type(body.get("revision")) is not int or body["revision"] != latest["revision"]:
                    raise Problem("The scenario changed in another window. Review the latest state and try again.", 409)
                pending = self.setting(db, "pending")
                connected = self.xero.public()["connected"]
                if latest["receipt"] and not connected:
                    raise Problem("Reconnect the Xero Demo Company to change this verified draft.", 409)
                if pending and (not connected or pending["date"] != proposal["date"]):
                    raise Problem("Verify the pending Xero change before applying a different date.", 409)
                if (not pending and proposal["date"] == latest["confirmed"]
                        and (not connected or latest["source"] == "xero")):
                    return self.state()
                if connected and not pending:
                    pending = {"date": proposal["date"], "key": str(uuid4())}
                    self.put(db, "pending", pending)
            receipt = None
            if connected:
                previous = json.loads(latest["receipt"]) if latest["receipt"] else {}
                try:
                    if previous and previous.get("tenant") != self.xero.session.get("tenant"):
                        raise Problem("Reconnect the Demo Company that owns this invoice.", 409)
                    receipt = self.xero.sync(proposal, pending["key"], previous.get("id"))
                except Exception as error:
                    message = str(error) if isinstance(error, Problem) else "The Xero receipt could not be verified."
                    with self.connection() as db:
                        self.put(db, "pending", {**pending, "message": message})
                    raise Problem(message, error.status if isinstance(error, Problem) else 502) from None
            with self.connection() as db:
                db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                           (latest["revision"]+1, proposal["date"], now(), "xero" if receipt else "preview",
                            json.dumps(receipt) if receipt else None))
                db.execute("DELETE FROM settings WHERE name='pending'")
            return self.state()

    def refresh_balance(self):
        if not self.balance_lock.acquire(blocking=False):
            raise Problem("A sandbox balance read is already running.", 409)
        try:
            cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(ROOT/"airwallex.ps1"), "balances", "get-current"]
            try:
                run = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=55, cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if run.returncode:
                    raise ValueError()
                rows = json.loads(run.stdout.lstrip("\ufeff"))
                if isinstance(rows, dict):
                    rows = rows.get("items", rows.get("data", []))
                currencies = {row["currency"]: row["available_amount"] for row in rows
                              if row.get("account_type") == "cash" and row["currency"] in ("AUD", "VND", "SGD", "USD", "JPY")}
                if len(currencies) != 5:
                    raise ValueError()
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
                raise Problem("Airwallex could not return fresh sandbox balances. Check Docker and the sandbox login.", 503) from None
            with self.connection() as db:
                self.put(db, "sandbox", {"at": now(), "currencies": currencies})
            return self.state()
        finally:
            self.balance_lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "CoastlineDemo/1"

    def log_message(self, fmt, *args):
        # OAuth callback query parameters must never enter logs.
        return

    def send(self, status, body=b"", mime="application/json", location=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self, method):
        demo = self.server.demo
        origin = self.headers.get("Host", "")
        hosts = {f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}
        if origin not in hosts:
            raise Problem("Open this demo on localhost.", 403)
        route = urlsplit(self.path)
        if method == "GET":
            if route.path == "/api/health":
                return self.send(200, {"app": "coastline-demo", "version": 1})
            if route.path == "/api/state":
                return self.send(200, demo.state())
            if route.path in STATIC:
                file, kind = STATIC[route.path]
                return self.send(200, (ASSETS/file).read_bytes(), kind)
            if route.path == "/source/coastline-order.pdf":
                return self.send(200, ORDER.read_bytes(), "application/pdf")
            if route.path == "/xero/callback":
                params = parse_qs(route.query)
                with demo.lock:
                    if "error" in params:
                        return self.send(303, b"", location="/?connection=cancelled")
                    try:
                        demo.xero.complete(params.get("state", [""])[0], params.get("code", [""])[0])
                    except Problem as error:
                        demo.xero.restore_error = str(error)
                        return self.send(303, b"", location="/?connection=failed")
                return self.send(303, b"", location="/?connection=ready")
        elif method == "POST":
            if self.headers.get("Origin") not in (None, "http://"+origin) or self.headers.get("X-Coastline-Request") != "1":
                raise Problem("Use the local demo controls for this request.", 403)
            size = int(self.headers.get("Content-Length", 0))
            if size < 0 or size > 4096:
                raise Problem("Request is too large.", 413)
            if self.headers.get_content_type() != "application/json":
                raise Problem("Expected a JSON request.", 415)
            try:
                payload = json.loads(self.rfile.read(size))
            except ValueError:
                raise Problem("Invalid JSON request.") from None
            if not isinstance(payload, dict):
                raise Problem("Expected a date-change object.")
            if route.path == "/api/events/go-live":
                return self.send(200, demo.change(payload))
            if route.path == "/api/airwallex/refresh":
                return self.send(200, demo.refresh_balance())
            if route.path == "/api/xero/connect":
                with demo.lock:
                    return self.send(200, {"url": demo.xero.begin(payload.get("clientId"))})
        raise Problem("Page not found.", 404)

    def handle_method(self, method):
        try:
            self.dispatch(method)
        except Problem as error:
            self.send(error.status, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            logging.error("Local demo request failed (%s).", type(error).__name__)
            self.send(500, {"error": "This request could not be completed. Refresh to inspect the last saved state."})

    def do_GET(self):
        self.handle_method("GET")

    def do_POST(self):
        self.handle_method("POST")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state-dir", type=Path, default=STORE)
    args = parser.parse_args()
    app = Demo(args.state_dir)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.demo = app
    print(f"Coastline demo ready at http://localhost:{args.port}", flush=True)
    server.serve_forever()
