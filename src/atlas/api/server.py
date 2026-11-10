"""Dependency-free HTTP server for the Atlas API (stdlib only; demo / frontend development).

Production serving (auth, uploads, FastAPI) comes later and will reuse atlas.api.service.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from atlas.api.service import MAX_UPLOAD_BYTES, DatasetStore, handle_request
from atlas.api.static import SECURITY_HEADERS, WEB_DIR_DEFAULT, resolve_static


def make_handler(
    store: DatasetStore, web_dir: Path | None = None
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict) -> None:
            payload = json.dumps(body, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(payload)

        def _send_static(self, path: str) -> None:
            assert web_dir is not None
            status, content_type, payload = resolve_static(web_dir, path)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload)

        def _dispatch(self) -> None:
            url = urlparse(self.path)
            if web_dir is not None and self.command == "GET" and not url.path.startswith("/v1"):
                self._send_static(url.path)
                return
            body = None
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_UPLOAD_BYTES:
                status, out = 413, {"error": {"code": "too_large", "message": "upload too large"}}
                self._send(status, out)
                return
            if length:
                body = self.rfile.read(length)
            status, out = handle_request(store, self.command, url.path, parse_qs(url.query), body)
            self._send(status, out)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _dispatch

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            # Chrome asks this before a page served from the internet may call a local server.
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()

        def log_message(self, fmt: str, *args: object) -> None:
            print(f"{self.address_string()} {fmt % args}")

    return Handler


def serve(
    store: DatasetStore,
    host: str = "127.0.0.1",
    port: int = 8000,
    web_dir: Path | None = WEB_DIR_DEFAULT,
) -> None:
    if web_dir is not None and not (web_dir / "index.html").is_file():
        print(f"note: no web UI found at {web_dir}; serving the API only")
        web_dir = None
    server = ThreadingHTTPServer((host, port), make_handler(store, web_dir))
    if web_dir is not None:
        print(f"Atlas web UI:  http://{host}:{port}/")
    print(f"Atlas API:     http://{host}:{port}/v1/health  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        server.server_close()
