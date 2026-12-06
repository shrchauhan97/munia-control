"""Local web server for the Munia Finance Control Center.

Binds to 127.0.0.1 only. The page is served with a strict Content-Security-Policy and
loads nothing from another origin: fonts, scripts and styles are all local files.
Role checks happen here on the server, never in the browser.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import queue
import sys
import threading
from urllib.parse import parse_qs, urlparse
import webbrowser

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import addons  # noqa: E402
import agent  # noqa: E402
import datapack  # noqa: E402
from control import Control  # noqa: E402

WEB = HERE / "web"
STATE_DIR = HERE.parent / ".local" / "munia-control"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
         ".woff2": "font/woff2", ".svg": "image/svg+xml", ".json": "application/json; charset=utf-8", ".ico": "image/x-icon"}


def build_handler(control, port):
    allowed_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    allowed_origins = {f"http://{host}" for host in allowed_hosts}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "MuniaControl"

        def log_message(self, *_):
            return

        # ------------------------------------------------------- plumbing
        def send(self, status, body, content_type="application/json; charset=utf-8", extra=None, csp=CSP):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, default=str).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def local_only(self):
            if self.headers.get("Host") not in allowed_hosts:
                self.send(421, {"ok": False, "message": "This server only answers on localhost."})
                return False
            return True

        def body(self):
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return None
            origin = self.headers.get("Origin")
            if origin and origin not in allowed_origins:
                return None
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 20000:
                    return {}
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                return data if isinstance(data, dict) else None
            except (ValueError, UnicodeDecodeError):
                return None

        # ------------------------------------------------------------ GET
        def do_GET(self):
            if not self.local_only():
                return
            url = urlparse(self.path)
            query = parse_qs(url.query)
            path = url.path
            if path == "/api/state":
                return self.send(200, dict(control.state(), chips=agent.CHIPS))
            if path == "/api/sandbox":
                return self.send(200, control.sandbox(refresh=query.get("refresh") == ["1"]))
            if path == "/api/health":
                return self.send(200, {"ok": True, "app": "munia-control", "awx": control.awx.status(),
                                       "epoch": control.store.epoch})
            if path == "/api/source":
                return self.source(query)
            if path == "/api/stream":
                return self.stream()
            if path.startswith("/source/") and path.endswith(".pdf"):
                key = path[len("/source/"):-4]
                name = datapack.PDFS.get(key)
                target = datapack.PACK_DIR / name if name else None
                if not target or not target.exists():
                    return self.send(404, {"ok": False, "message": "No such source document."})
                # The evidence drawer frames this file, and the browser's PDF viewer needs its own embed.
                return self.send(200, target.read_bytes(), "application/pdf",
                                 {"Content-Disposition": f'inline; filename="{name}"'}, csp="frame-ancestors 'self'")
            if path in ("/", "/index.html"):
                return self.file(WEB / "index.html")
            if path.startswith("/static/"):
                target = (WEB / path[len("/static/"):]).resolve()
                if WEB.resolve() in target.parents and target.is_file():
                    return self.file(target)
            return self.send(404, {"ok": False, "message": "Not found."})

        def file(self, target):
            kind = TYPES.get(target.suffix) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self.send(200, target.read_bytes(), kind)

        def source(self, query):
            sheet = (query.get("sheet") or [""])[0]
            try:
                row = int((query.get("row") or ["0"])[0])
            except ValueError:
                row = 0
            file = (query.get("file") or [datapack.EXTRACT])[0]
            if file == datapack.SCHEDULE:
                for entry in control.pack.schedule["rows"]:
                    if entry["row"] == row:
                        return self.send(200, {"ok": True, "sheet": control.pack.schedule["sheet"], "row": row,
                                               "file": file, "header": ["Payee", "Country", "Currency", "Amount", "Timing", "Paid via"],
                                               "values": [entry["payee"], entry["country"], entry["currency"], entry["amount_text"],
                                                          entry["timing"], entry["via"]]})
                return self.send(404, {"ok": False, "message": "That row is not in the supplier schedule."})
            found = control.pack.source_row(sheet, row)
            if not found and sheet == "Read me":
                rows = control.pack.raw.get("Read me") or []
                if 1 <= row <= len(rows):
                    found = {"sheet": sheet, "row": row, "header": ["Note"], "values": rows[row - 1][:1]}
            if not found:
                return self.send(404, {"ok": False, "message": "That row is not in the extract."})
            return self.send(200, dict(found, ok=True, file=file))

        def stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            listener = control.listen()
            try:
                self.wfile.write(f"event: hello\ndata: {json.dumps({'version': control.version})}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        kind, payload = listener.get(timeout=15)
                        chunk = f"event: {kind}\ndata: {json.dumps(payload, default=str)}\n\n"
                    except queue.Empty:
                        chunk = ": keep-alive\n\n"
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionError, OSError):
                pass
            finally:
                control.unlisten(listener)

        # ----------------------------------------------------------- POST
        def do_POST(self):
            if not self.local_only():
                return
            data = self.body()
            if data is None:
                return self.send(415, {"ok": False, "message": "Send JSON from this page."})
            path = urlparse(self.path).path
            role = str(data.get("role") or "")
            if path == "/api/message":
                agent.post(control, role, str(data.get("text") or ""))
                return self.send(200, {"ok": True})
            if path == "/api/action":
                status, body = control.act(role, str(data.get("action") or ""), data.get("item"),
                                           data.get("params") if isinstance(data.get("params"), dict) else None,
                                           bool(data.get("confirm")))
                return self.send(status, body)
            return self.send(404, {"ok": False, "message": "Not found."})

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Munia Finance Control Center")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--offline-rehearsal", action="store_true",
                        help="Never call Airwallex. Reads come from the last live snapshot and writes are rehearsed only.")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--state-dir", default=str(STATE_DIR))
    args = parser.parse_args()

    control = Control(args.state_dir, offline=args.offline_rehearsal)
    addons.install(control)
    threading.Thread(target=control.sandbox, kwargs={"refresh": True}, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), build_handler(control, args.port))
    server.daemon_threads = True
    url = f"http://localhost:{args.port}"
    mode = "offline rehearsal" if args.offline_rehearsal else "live sandbox"
    print(f"Munia Finance Control Center: {url}  ({mode})", flush=True)
    if not args.no_browser:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
