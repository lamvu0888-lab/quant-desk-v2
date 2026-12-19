"""Allow-listed static files only. No credential-bearing HTTP endpoints."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import mimetypes

ROOT = Path(__file__).resolve().parents[1] / "executor-extension"


class Static(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        file = self.path.removeprefix("/") or "index.html"
        if self.headers.get("Host") != "127.0.0.1:8770" or file not in (
            "index.html",
            "ui.js",
            "tradovate.js",
            "dxtrade.js",
            "link.js",
            "style.css",
            "studio.css",
            "studio.js",
            "flow.js",
            "inspect.js",
        ):
            self.send_error(404)
            return
        data = (ROOT / file).read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type", mimetypes.guess_type(file)[0] + "; charset=utf-8"
        )
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src ws://127.0.0.1:8769; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start():
    s = ThreadingHTTPServer(("127.0.0.1", 8770), Static)
    Thread(target=s.serve_forever, daemon=True).start()
    return s
