"""Local state for the control center: one SQLite file under .local/munia-control/.

The audit table is append-only. SQLite triggers refuse UPDATE and DELETE, so a demo
reset adds a marker row and never rewrites history. Sandbox objects the app creates
are remembered across resets so they are reused or cleaned up, never orphaned.
"""
from datetime import datetime, timezone
import json
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL,
    rule_cited TEXT NOT NULL DEFAULT '',
    source_citation TEXT NOT NULL DEFAULT '',
    request_id TEXT NOT NULL DEFAULT '',
    airwallex_receipt_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    role TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS objects (
    ref TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    awx_id TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    command TEXT NOT NULL,
    mode TEXT NOT NULL,
    ok INTEGER NOT NULL,
    ms INTEGER NOT NULL,
    request_id TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '',
    response TEXT NOT NULL DEFAULT ''
);
"""

DECISIONS = ("APPROVED", "BLOCKED_403", "HELD_BY_POLICY", "HARD_GATE_REFUSAL", "RECORDED")


def stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)

    # ----------------------------------------------------------- key/value
    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def put(self, key, value):
        with self.lock:
            self.db.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    @property
    def epoch(self):
        return self.get("epoch", 1)

    # --------------------------------------------------------------- audit
    def audit(self, actor_role, action, decision, subject="", rule_cited="", source_citation="",
              request_id="", airwallex_receipt_id="", detail=""):
        if decision not in DECISIONS:
            raise ValueError(f"Unknown audit decision: {decision}")
        with self.lock:
            cursor = self.db.execute(
                "INSERT INTO audit (at, epoch, actor_role, action, subject, decision, rule_cited, source_citation, "
                "request_id, airwallex_receipt_id, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (stamp(), self.epoch, actor_role, action, subject, decision, rule_cited, source_citation,
                 request_id or "", airwallex_receipt_id or "", detail))
            return cursor.lastrowid

    def audit_rows(self, limit=400):
        with self.lock:
            rows = self.db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def audit_count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) AS n FROM audit").fetchone()["n"]

    # ------------------------------------------------------------ messages
    def add_message(self, role, body):
        with self.lock:
            at = stamp()
            cursor = self.db.execute("INSERT INTO messages (at, epoch, role, body) VALUES (?, ?, ?, ?)",
                                     (at, self.epoch, role, json.dumps(body, default=str)))
            return {"id": cursor.lastrowid, "at": at, "role": role, "body": body}

    def update_message(self, message_id, body):
        with self.lock:
            self.db.execute("UPDATE messages SET body = ? WHERE id = ?", (json.dumps(body, default=str), message_id))

    def messages(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM messages WHERE epoch = ? ORDER BY id", (self.epoch,)).fetchall()
        return [{"id": row["id"], "at": row["at"], "role": row["role"], "body": json.loads(row["body"])} for row in rows]

    # ------------------------------------------------------ sandbox objects
    def remember(self, ref, kind, awx_id, data=None):
        with self.lock:
            self.db.execute(
                "INSERT INTO objects (ref, kind, awx_id, epoch, created_at, data) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(ref) DO UPDATE SET awx_id = excluded.awx_id, epoch = excluded.epoch, "
                "created_at = excluded.created_at, data = excluded.data",
                (ref, kind, awx_id, self.epoch, stamp(), json.dumps(data or {}, default=str)))

    def recall(self, ref):
        with self.lock:
            row = self.db.execute("SELECT * FROM objects WHERE ref = ?", (ref,)).fetchone()
        return dict(row, data=json.loads(row["data"])) if row else None

    def forget(self, ref, awx_id=None):
        """Drop a remembered object. With awx_id, only if the ref still points at that object."""
        with self.lock:
            if awx_id is None:
                self.db.execute("DELETE FROM objects WHERE ref = ?", (ref,))
            else:
                self.db.execute("DELETE FROM objects WHERE ref = ? AND awx_id = ?", (ref, awx_id))

    def objects(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM objects ORDER BY created_at").fetchall()
        return [dict(row, data=json.loads(row["data"])) for row in rows]

    # ---------------------------------------------------------- CLI calls
    def log_call(self, result, payload=None):
        with self.lock:
            self.db.execute(
                "INSERT INTO calls (at, epoch, command, mode, ok, ms, request_id, payload, response) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (result.get("at") or stamp(), self.epoch, result.get("command", ""), result.get("mode", ""),
                 1 if result.get("ok") else 0, int(result.get("ms") or 0), result.get("request_id") or "",
                 json.dumps(payload, default=str) if payload is not None else "",
                 json.dumps(result.get("data") if result.get("ok") else {"error": result.get("error")}, default=str)[:60000]))

    def calls(self, limit=60):
        with self.lock:
            rows = self.db.execute("SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for row in rows:
            entry = dict(row)
            entry["ok"] = bool(entry["ok"])
            for key in ("payload", "response"):
                try:
                    entry[key] = json.loads(entry[key]) if entry[key] else None
                except ValueError:
                    pass
            out.append(entry)
        return out

    # --------------------------------------------------------------- reset
    def reset(self, actor_role="presenter"):
        """Start a new demo run. History stays; the audit log gets a marker row."""
        with self.lock:
            previous = self.epoch
            self.put("epoch", previous + 1)
            for key in ("policy", "sim", "staged"):
                self.db.execute("DELETE FROM kv WHERE key = ?", (key,))
            self.audit(actor_role, "reset_demo_state", "RECORDED", subject=f"run {previous + 1}",
                       detail=f"Demo state reset. Run {previous} is preserved above this row.")
            return previous + 1
