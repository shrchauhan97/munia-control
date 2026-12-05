"""Project Munia's contractor ledger and let a local presenter or agent drive the rehearsal."""

import argparse
import json
import threading
from datetime import date
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from openpyxl import load_workbook


HERE = Path(__file__).resolve().parent
BOOK = HERE.parent / "materials/Munia_Data_Pack/Munia_Labs_Finance_Extract.xlsx"
SHEET = "Supplier payments"
FOCUS = ("ML contractor B", "2026-07-30")
PORT = 8772
HEADER = "X-Munia-Rehearsal"


class Ledger:
    def __init__(self, path=BOOK):
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            iterator = iter(book[SHEET].values)
            columns = next(iterator)
            entries = []
            for number, values in enumerate(iterator, 2):
                row = dict(zip(columns, values))
                if row["Country"] != "Vietnam" or row["Currency"] != "VND":
                    continue
                if not str(row["Payee"]).startswith("ML contractor "):
                    continue
                entries.append({
                    "row": number, "payee": row["Payee"],
                    "date": row["Paid on"].date().isoformat(),
                    "amount": int(row["Amount (payee currency)"]), "note": row["Notes"] or "",
                })
        finally:
            book.close()
        entries.sort(key=lambda row: (row["date"], row["row"]))
        self.by_row = {row["row"]: row for row in entries}
        self.payments = [row for row in entries if row["amount"] > 0]
        self.issue = next(row for row in self.payments if (row["payee"], row["date"]) == FOCUS)
        self.prior = next(row for row in reversed(self.payments)
                          if row["date"] < self.issue["date"] and self.same_payment(row, self.issue))
        self.offset = next(row for row in entries if row["payee"] == self.issue["payee"]
                           and row["date"] > self.issue["date"] and row["amount"] == 0
                           and "duplicate" in row["note"].lower())
        self.gaps = []
        last = {}
        for row in self.payments:
            key = (row["payee"], row["amount"])
            if key in last:
                earlier = last[key]
                days = (date.fromisoformat(row["date"]) - date.fromisoformat(earlier["date"])).days
                self.gaps.append({"entry": row, "prior": earlier, "days": days})
            last[key] = row

    @staticmethod
    def same_payment(left, right):
        return (left["payee"], left["amount"]) == (right["payee"], right["amount"])

    @staticmethod
    def public(row):
        return {key: row[key] for key in ("row", "payee", "date", "amount")}

    def flagged(self, days):
        return [match for match in self.gaps if match["days"] <= days]

    def fitted_windows(self):
        return [days for days in range(1, 61)
                if [m["entry"]["row"] for m in self.flagged(days)] == [self.issue["row"]]]

    def evidence(self):
        return {
            "issue": self.public(self.issue), "prior": self.public(self.prior),
            "priorHistory": [self.public(row) for row in self.payments
                             if row["payee"] == self.issue["payee"] and row["date"] < self.issue["date"]],
            "correction": self.public(self.offset), "count": len(self.payments),
            "sheet": SHEET, "from": self.payments[0]["date"], "to": self.payments[-1]["date"],
        }

    def result(self, days):
        return [{"row": m["entry"]["row"], "date": m["entry"]["date"], "payee": m["entry"]["payee"],
                 "amount": m["entry"]["amount"], "priorRow": m["prior"]["row"],
                 "priorDate": m["prior"]["date"], "days": m["days"]} for m in self.flagged(days)]

    def next_run(self, days):
        latest = date.fromisoformat(self.payments[-1]["date"])
        scheduled = date(latest.year + latest.month // 12, latest.month % 12 + 1, 28)
        last_per_payee = {r["payee"]: r for r in self.payments if r["date"][:7] == latest.isoformat()[:7]}
        candidates = list(last_per_payee.values())
        held = [r for r in candidates if (scheduled - date.fromisoformat(r["date"])).days <= days]
        total = sum(r["amount"] for r in candidates)
        return {"date": scheduled.isoformat(), "count": len(candidates), "total": total,
                "held": len(held), "toCheck": total - sum(r["amount"] for r in held)}


def read_wallet():
    request = Request("http://127.0.0.1:8765/api/airwallex/refresh", data=b"{}",
                      headers={"Content-Type": "application/json", "X-Coastline-Request": "1"})
    with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
        wallet = json.load(response)["sandbox"]
    available = Decimal(str(wallet["currencies"]["VND"]))
    if not available.is_finite() or not isinstance(wallet["at"], str):
        raise ValueError("Invalid sandbox balance.")
    return {"at": wallet["at"], "availableVnd": float(available)}


class Room:
    def __init__(self):
        self.ledger = Ledger()
        self.lock = threading.Lock()
        self.phase = "vote"
        self.vote = None
        self.days = 30
        self.optimized = False
        self.answer = None
        self.wallet = None
        self.revision = 0

    def snapshot(self):
        return {"phase": self.phase, "vote": self.vote, "days": self.days, "revision": self.revision,
                "optimized": self.optimized, "case": self.ledger.evidence(), "answer": self.answer,
                "fittedWindows": self.ledger.fitted_windows() if self.optimized else [],
                "flags": self.ledger.result(self.days), "nextRun": self.ledger.next_run(self.days),
                "wallet": self.wallet}

    def change(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Expected an object.")
        action = payload.get("action")
        if action == "reset":
            self.phase, self.vote, self.days, self.optimized = "vote", None, 30, False
            self.answer = None
            self.wallet = None
        elif action == "vote" and payload.get("choice") in ("review", "release"):
            self.vote, self.phase = payload["choice"], "reveal"
        elif action == "rule":
            days = payload.get("days")
            if type(days) is not int or not 1 <= days <= 60:
                raise ValueError("Choose a lookback between 1 and 60 days.")
            self.phase, self.days, self.optimized = "rule", days, False
        elif action == "find":
            options = self.ledger.fitted_windows()
            if not options:
                raise ValueError("No tested window isolates the documented duplicate.")
            self.phase, self.days, self.optimized = "rule", options[0], True
        elif action == "board" and self.phase in ("rule", "board"):
            self.phase = "board"
        elif action == "publish":
            question, answer, rows = payload.get("question"), payload.get("answer"), payload.get("rows")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 160:
                raise ValueError("Give the panel question in 1–160 characters.")
            if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 650:
                raise ValueError("Give the answer in 1–650 characters.")
            if (not isinstance(rows, list) or not 1 <= len(rows) <= 5
                    or any(type(n) is not int or n not in self.ledger.by_row for n in rows)):
                raise ValueError("Cite one to five contractor rows from Supplier payments.")
            self.answer = {"question": question.strip(), "text": answer.strip(),
                           "evidence": [self.ledger.by_row[n] for n in dict.fromkeys(rows)]}
            self.phase = "answer"
        else:
            raise ValueError("Unknown decision for this rehearsal.")
        self.revision += 1
        return self.snapshot()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_content(self, data, mime="application/json", code=200):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def local_request(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"localhost:{port}", f"127.0.0.1:{port}"}

    def do_GET(self):
        if not self.local_request():
            return self.send_content({"error": "Open the local rehearsal."}, code=403)
        assets = {"/": ("index.html", "text/html"), "/stage.css": ("stage.css", "text/css"),
                  "/stage.js": ("stage.js", "text/javascript")}
        if self.path in assets:
            name, mime = assets[self.path]
            return self.send_content((HERE / name).read_bytes(), mime)
        if self.path == "/state":
            with self.server.room.lock:
                state = self.server.room.snapshot()
            return self.send_content(state)
        return self.send_content({"error": "Page not found."}, code=404)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (not self.local_request() or self.headers.get(HEADER) != "1"
                or origin not in (None, "http://" + str(self.headers.get("Host")))):
            return self.send_content({"error": "Use the local rehearsal controls."}, code=403)
        if self.path != "/control":
            return self.send_content({"error": "Page not found."}, code=404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 8192:
                raise ValueError("Expected a small JSON command.")
            payload = json.loads(self.rfile.read(size))
            if isinstance(payload, dict) and payload.get("action") == "wallet":
                with self.server.room.lock:
                    if self.server.room.phase != "board":
                        raise ValueError("Open the board note for the staged run first.")
                    revision = self.server.room.revision
                try:
                    wallet = read_wallet()
                except (OSError, URLError, ValueError, KeyError, TypeError, InvalidOperation):
                    return self.send_content({"error": "Airwallex could not confirm a fresh balance. Check Docker, the sandbox login and the local balance service on port 8765."}, code=503)
                with self.server.room.lock:
                    if revision != self.server.room.revision:
                        return self.send_content({"error": "The rule changed during the balance read. Check the current run again."}, code=409)
                    self.server.room.wallet = wallet
                    self.server.room.revision += 1
                    state = self.server.room.snapshot()
                return self.send_content(state)
            with self.server.room.lock:
                state = self.server.room.change(payload)
            return self.send_content(state)
        except (ValueError, UnicodeError) as error:
            return self.send_content({"error": str(error)}, code=400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "inspect", "find", "board", "wallet", "reset"):
        commands.add_parser(name)
    commands.add_parser("rule", help="Project a lookback of 1–60 days").add_argument("days", type=int)
    publish = commands.add_parser("publish", help="Project an original answer with its source rows")
    publish.add_argument("--question", required=True)
    publish.add_argument("--answer", required=True)
    publish.add_argument("--rows", required=True, type=int, nargs="+")
    args = parser.parse_args()
    if args.command == "serve":
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        server.room = Room()
        print(f"Munia rehearsal at http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()
        return
    url = f"http://127.0.0.1:{args.port}"
    if args.command == "inspect":
        request = Request(url + "/state")
    else:
        payload = {"action": args.command}
        if args.command == "rule":
            payload["days"] = args.days
        elif args.command == "publish":
            payload.update(question=args.question, answer=args.answer, rows=args.rows)
        request = Request(url + "/control", data=json.dumps(payload).encode(),
                          headers={HEADER: "1", "Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=4) as response:
            state = json.load(response)
    except URLError as error:
        parser.exit(1, f"Could not control the rehearsal. Start the local server and check the command ({error.reason}).\n")
    print(json.dumps({"phase": state["phase"], "days": state["days"], "flagged": len(state["flags"]),
                      "checked": state["case"]["count"], "rows": [r["row"] for r in state["flags"]],
                      "documentedDuplicateCaught": any(r["row"] == state["case"]["issue"]["row"] for r in state["flags"]),
                      "fittedWindows": state["fittedWindows"],
                      "stagedRun": state["nextRun"], "wallet": state["wallet"],
                      "projectedAnswer": state["answer"] if state["phase"] == "answer" else None}, ensure_ascii=True))


if __name__ == "__main__":
    main()
