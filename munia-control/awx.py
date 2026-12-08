"""Adapter for the Airwallex CLI running against the Singapore sandbox.

Every call goes through one place: argv is built as a list (no shell), JSON bodies
go in on stdin, card data is withheld before a result leaves this module, and each
successful read is kept as a snapshot so the demo still reads if Docker or the
network drops. Writes are never replayed from the snapshot and never invented.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid

IMAGE = "airwallex-interview-cli:0.5.2"
VOLUME = "type=volume,src=airwallex-interview-sandbox-home,dst=/home/node"
ACCOUNT = os.environ.get("AWX_ACCOUNT_ID", "")
READ_ACTIONS = {"get", "list", "get-current", "list-summaries", "whoami", "generate", "get-limits"}
POST_READS = {"generate"}  # reads the API serves over POST, which the CLI only runs with --confirm
FORBIDDEN = {("auth", "login"), ("auth", "logout"), ("transfers", "create"), ("conversions", "create"),
             ("beneficiaries", "create"), ("beneficiaries", "update"), ("beneficiaries", "delete")}

WITHHELD = "[withheld]"
CARD_KEYS = re.compile(r"^(card_number|pan|cvv|cvc|expiry|expiry_month|expiry_year|name_on_card|number_last4|last4)$")
CARD_DIGITS = [re.compile(r"\b\d{13,19}\b"), re.compile(r"\b\d{4,6}[*xX•]{2,}\d{2,4}\b"),
               re.compile(r"[*xX•]{4,}\s?\d{4}\b")]
SECRET_KEYS = re.compile(r"^(authorization|client_secret|access_token|refresh_token|api_key|token)$", re.I)
PERSONAL_KEYS = re.compile(r"^(personal_id_number|personal_mobile_number|date_of_birth|personal_email)$")
BANK_KEYS = re.compile(r"^(iban|account_number|account_routing_value\d*|bank_account_number)$")
TRANSIENT = "no valid credentials"


def new_request_id():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact(node, card_context=False):
    """Withhold card numbers, security codes, expiry and credentials anywhere in a result."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if CARD_KEYS.match(key) or SECRET_KEYS.match(key) or PERSONAL_KEYS.match(key):
                out[key] = WITHHELD
            elif BANK_KEYS.match(key) and isinstance(value, str) and len(value) > 4:
                out[key] = "ending " + value[-4:]
            else:
                out[key] = redact(value, card_context)
        return out
    if isinstance(node, list):
        return [redact(value, card_context) for value in node]
    if isinstance(node, str) and card_context:
        for pattern in CARD_DIGITS:
            node = pattern.sub(WITHHELD, node)
    return node


def docker_runner(argv, body, timeout):
    """Default runner: native `airwallex` CLI on macOS/Linux when installed, else the Docker CLI container."""
    local_bin = os.environ.get("AWX_CLI_BIN") or (shutil.which("airwallex") if os.name != "nt" else None)
    full = [local_bin] + argv if local_bin else ["docker", "run", "--rm", "-i", "--mount", VOLUME, IMAGE] + argv
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if body is None:
        done = subprocess.run(full, capture_output=True, timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL)
    else:
        done = subprocess.run(full, capture_output=True, timeout=timeout, creationflags=flags, input=body)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


class Airwallex:
    def __init__(self, cache_path, runner=None, offline=False, on_call=None):
        self.cache_path = Path(cache_path)
        self.runner = runner or docker_runner
        self._account = ACCOUNT or ("acct_sandbox" if runner is not None else None)
        self.offline = offline
        self.on_call = on_call
        self.lock = threading.Lock()
        self.last_live = None
        self.last_error = None
        try:
            self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.cache = {"saved_at": None, "reads": {}}

    def _resolve_account(self):
        if self._account is not None:
            return self._account
        code, out, _ = self.runner(["--compact", "auth", "accounts"], None, 15)
        if code == 0 and out.strip():
            try:
                items = json.loads(out).get("items") or []
                chosen = next((a for a in items if a.get("name") == "Sandbox Business" and a.get("account_id")), None)
                if not chosen and items:
                    chosen = items[0]
                if chosen and chosen.get("account_id"):
                    self._account = chosen["account_id"]
                    return self._account
            except ValueError:
                pass
        return ""

    # ---------------------------------------------------------------- state
    def status(self):
        if self.offline:
            mode = "offline"
        elif self.last_error and not self.last_live:
            mode = "cached"
        elif self.last_error and self.last_live and self.last_error["at"] > self.last_live:
            mode = "cached"
        else:
            mode = "live"
        return {"mode": mode, "offline": self.offline, "last_live": self.last_live,
                "snapshot_at": self.cache.get("saved_at"),
                "error": (self.last_error or {}).get("message") if mode == "cached" else None,
                "account": self._account or "sandbox", "environment": "Sandbox, Singapore"}

    def _save_cache(self):
        self.cache["saved_at"] = now()
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache, indent=1), encoding="utf-8")
        except OSError:
            pass

    # ----------------------------------------------------------------- call
    def call(self, words, ids=(), flags=None, body=None, dry=False, confirm=False, account=False,
             timeout=40, log=True):
        """Run one CLI command. `words` is the command, e.g. ("invoices", "create")."""
        words, ids = list(words), list(ids)
        resource, action = words[0], words[-1]
        if (resource, action) in FORBIDDEN or "--prod" in words:
            raise PermissionError(f"The control center never runs `{resource} {action}`.")
        read = action in READ_ACTIONS
        argv = ["--compact"]
        if dry:
            argv.append("--dry-run")
        elif (confirm and not read) or action in POST_READS:
            argv.append("--confirm")
        argv += words + ids
        for key, value in (flags or {}).items():
            argv += [key] if value is True else [key, str(value)]
        if account:
            acct = self._resolve_account()
            if acct:
                argv += ["--account-id", acct]
        payload = None
        if body is not None:
            argv.append("--data-stdin")
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        display = "airwallex " + " ".join(a for a in argv if a != "--compact")
        key = " ".join(words + ids + [f"{k}={v}" for k, v in sorted((flags or {}).items())])
        request_id = body.get("request_id") if isinstance(body, dict) else None
        result = {"command": display, "request_id": request_id, "at": now(), "ms": 0, "read": read, "dry": dry}
        cards = resource in ("cards", "cardholders", "issuing-transactions")

        if self.offline:
            cached = self.cache["reads"].get(key) if read else None
            if cached:
                result.update(ok=True, mode="cached", data=cached["data"], cached_at=cached["at"])
            else:
                result.update(ok=False, mode="offline", data=None,
                              error="Offline rehearsal. Nothing was sent to Airwallex.")
            return self._finish(result, body, log)

        started = time.perf_counter()
        for attempt in (1, 2):
            try:
                code, out, err = self.runner(argv, payload, timeout)
            except subprocess.TimeoutExpired:
                code, out, err = None, "", "The Airwallex CLI did not answer in time."
            except OSError as problem:
                code, out, err = None, "", f"Docker could not be started: {problem}"
            # The CLI's login file is shared by every container. A second container can catch it
            # mid-rewrite and report no credentials before anything is sent, so one retry is safe.
            if code in (0, None) or attempt == 2 or TRANSIENT not in (err or out).lower():
                break
            time.sleep(0.7)
        result["ms"] = int((time.perf_counter() - started) * 1000)

        data = None
        if code == 0:
            try:
                data = json.loads(out) if out.strip() else {}
            except ValueError:
                data = {"text": out.strip()[:4000]}
            data = redact(data, cards)
            result.update(ok=True, mode="dry-run" if dry else "live", data=data)
            self.last_live = result["at"]
            if read and not dry:
                with self.lock:
                    self.cache["reads"][key] = {"at": result["at"], "data": data}
                    self._save_cache()
        else:
            message, detail = self._error(err or out)
            self.last_error = {"at": result["at"], "message": message}
            cached = self.cache["reads"].get(key) if read else None
            api_error = detail is not None
            if cached and not api_error:
                result.update(ok=True, mode="cached", data=cached["data"], cached_at=cached["at"], error=message)
            else:
                result.update(ok=False, mode="error", data=None, error=message,
                              api=redact(detail, cards) if detail else None)
        return self._finish(result, body, log)

    def _finish(self, result, body, log):
        if log and self.on_call:
            try:
                self.on_call(result, redact(body) if body is not None else None)
            except Exception:
                pass
        return result

    @staticmethod
    def _error(text):
        """Return (message, api_detail). api_detail is set when Airwallex itself answered."""
        text = (text or "").strip()
        parsed = {}
        for candidate in (text, text.splitlines()[-1] if text else ""):
            try:
                parsed = json.loads(candidate) if candidate else {}
                break
            except ValueError:
                continue
        api = (parsed.get("api_response") or {}) if isinstance(parsed, dict) else {}
        body = api.get("body") if isinstance(api.get("body"), dict) else None
        if body:
            source = f" ({body['source']})" if body.get("source") else ""
            return f"{body.get('message', 'Airwallex refused the request')}{source}", {
                "code": body.get("code"), "http_status": api.get("http_status"), "source": body.get("source")}
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            return parsed["error"].get("message", "The CLI reported an error"), None
        lowered = text.lower()
        if "docker" in lowered or "daemon" in lowered or "pipe" in lowered:
            return "Docker Desktop is not running, so the Airwallex CLI could not start.", None
        return (text[:300] or "The Airwallex CLI returned an error."), None

    # ------------------------------------------------------- common reads
    def read(self, words, ids=(), flags=None, account=False, log=False):
        return self.call(words, ids=ids, flags=flags, account=account, log=log)

    def snapshot(self):
        """The live reads behind the Sandbox tab. Each entry says whether it is live or cached."""
        wanted = [
            ("whoami", ("auth", "whoami"), {}, False),
            ("balances", ("balances", "get-current"), {}, True),
            ("customers", ("billing-customers", "list"), {"--page-size": 50}, False),
            ("invoices", ("invoices", "list"), {"--page-size": 50}, False),
            ("products", ("products", "list"), {"--page-size": 50}, False),
            ("cards", ("cards", "list"), {}, True),
            ("cardholders", ("cardholders", "list"), {}, True),
            ("beneficiaries", ("beneficiaries", "list"), {}, True),
            ("global_accounts", ("global-accounts", "list"), {}, True),
        ]
        out = {}
        threads = []
        gate = threading.Semaphore(3)

        def fetch(name, words, flags, account):
            with gate:
                out[name] = self.call(words, flags=flags, account=account, log=False)

        # whoami goes first and alone: if the login needs refreshing, one container does it.
        fetch(*wanted[0])
        for entry in wanted[1:]:
            thread = threading.Thread(target=fetch, args=entry, daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join(timeout=90)
        return out
