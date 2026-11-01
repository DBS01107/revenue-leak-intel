"""Static file serving for the bundled web UI (stdlib; no framework).

Only files under the web directory with an allowed extension are served; anything else
(including path-traversal attempts, the tests folder and package.json) is a plain 404.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

WEB_DIR_DEFAULT = Path(__file__).resolve().parents[3] / "web"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}
_BLOCKED_TOP_LEVEL = {"tests", "node_modules"}

# Everything the UI loads comes from this origin; no inline scripts or styles.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def resolve_static(web_dir: Path, url_path: str) -> tuple[int, str, bytes]:
    """Return (status, content_type, body) for GET url_path. 404 for anything not allowed."""
    not_found = (404, "text/plain; charset=utf-8", b"not found")
    path = unquote(url_path)
    if "\x00" in path or "\\" in path:
        return not_found
    if path in ("", "/"):
        path = "/index.html"
    relative = Path(path.lstrip("/"))
    if any(part in ("..", "") or part.startswith(".") for part in relative.parts):
        return not_found
    if relative.parts and relative.parts[0] in _BLOCKED_TOP_LEVEL:
        return not_found
    root = web_dir.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return not_found
    content_type = CONTENT_TYPES.get(target.suffix.lower())
    if content_type is None:
        return not_found
    return 200, content_type, target.read_bytes()
