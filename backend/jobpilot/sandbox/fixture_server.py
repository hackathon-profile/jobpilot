"""Tiny local web server that serves fixture files and records every POST.

Binds to 127.0.0.1 only. POSTs are recorded in the ledger and answered with a harmless
page. Nothing is forwarded anywhere. /redirect?to=URL exists to test redirect handling.
"""
from __future__ import annotations

import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

_TYPES = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".json": "application/json", ".css": "text/css", ".png": "image/png",
}


class FixtureServer:
    def __init__(self, root, ledger, host: str = "127.0.0.1", port: int = 0):
        self.root = Path(root).resolve()
        self.ledger = ledger
        self.hits = []          # paths requested via GET (lets tests prove a server was never reached)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body: bytes, ctype="text/html; charset=utf-8", headers=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parts = urlsplit(self.path)
                outer.hits.append(parts.path)
                if parts.path == "/":
                    names = sorted(p.name for p in outer.root.iterdir() if p.is_file())
                    links = "".join(f'<li><a href="/{html.escape(n)}">{html.escape(n)}</a></li>' for n in names)
                    return self._send(200, f"<h1>Sandbox fixtures</h1><ul>{links}</ul>".encode())
                if parts.path == "/redirect":
                    target = parse_qs(parts.query).get("to", [""])[0]
                    return self._send(302, b"", headers={"Location": target})
                rel = unquote(parts.path).lstrip("/")
                target = (outer.root / rel).resolve()
                if outer.root not in target.parents and target != outer.root:
                    return self._send(403, b"forbidden")
                if not target.is_file():
                    return self._send(404, b"not found")
                ctype = _TYPES.get(target.suffix.lower(), "text/plain; charset=utf-8")
                return self._send(200, target.read_bytes(), ctype)

            def do_POST(self):
                length = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
                body = self.rfile.read(length).decode("utf-8", "replace")
                fields = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(body).items()}
                outer.ledger.record("server_post", path=urlsplit(self.path).path, fields=fields)
                self._send(200, b"<html><body><h1>Request recorded</h1>"
                                b"<p>The sandbox server received your POST. No real action was taken.</p></body></html>")

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self._thread = None

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self):
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
