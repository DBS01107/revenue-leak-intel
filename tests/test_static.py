import json
import pathlib
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from atlas.api import Dataset, DatasetStore
from atlas.api.server import make_handler
from atlas.api.static import SECURITY_HEADERS, WEB_DIR_DEFAULT, resolve_static
from atlas.simulator import SimConfig, simulate


def _web(tmp: str) -> pathlib.Path:
    root = pathlib.Path(tmp) / "web"
    (root / "js").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "index.html").write_text("<h1>hi</h1>")
    (root / "js" / "app.js").write_text("export {}")
    (root / "styles.css").write_text("body{}")
    (root / "package.json").write_text("{}")
    (root / "notes.txt").write_text("x")
    (root / "tests" / "a.test.js").write_text("x")
    (root / ".secret.html").write_text("x")
    (pathlib.Path(tmp) / "outside.html").write_text("SECRET")
    return root


def test_serves_allowed_files_with_content_types() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        web = _web(tmp)
        assert resolve_static(web, "/")[:2] == (200, "text/html; charset=utf-8")
        assert resolve_static(web, "/index.html")[2] == b"<h1>hi</h1>"
        assert resolve_static(web, "/js/app.js")[:2] == (200, "text/javascript; charset=utf-8")
        assert resolve_static(web, "/styles.css")[:2] == (200, "text/css; charset=utf-8")


def test_everything_else_is_a_404() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        web = _web(tmp)
        blocked = [
            "/missing.html", "/notes.txt", "/package.json", "/tests/a.test.js", "/.secret.html",
            "/../outside.html", "/%2e%2e/outside.html", "/js/../../outside.html",
            "/js/%2e%2e/%2e%2e/outside.html", "/..%2foutside.html", "/js", "/js/",
            "/index.html%00.css", "\\..\\outside.html", "//outside.html",
        ]  # fmt: skip
        for path in blocked:
            assert resolve_static(web, path)[0] == 404, path
        assert b"SECRET" not in resolve_static(web, "/../outside.html")[2]


def test_real_web_directory_ships_an_index_and_no_inline_code() -> None:
    status, ctype, body = resolve_static(WEB_DIR_DEFAULT, "/")
    assert status == 200
    assert ctype.startswith("text/html")
    html = body.decode("utf-8")
    assert 'type="module"' in html
    assert "<script>" not in html  # CSP forbids inline scripts
    assert "style=" not in html  # ...and inline styles


def test_server_serves_ui_and_api_with_security_headers() -> None:
    cfg = SimConfig(seed=3, n_stores=2, n_skus=4, n_days=40)
    store = DatasetStore()
    store.add(Dataset("demo", "demo", True, cfg.tier, simulate(cfg).observations))
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store, WEB_DIR_DEFAULT))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/") as resp:
            assert resp.status == 200
            for name, value in SECURITY_HEADERS.items():
                assert resp.headers[name] == value
        with urllib.request.urlopen(base + "/v1/datasets") as resp:
            items = json.load(resp)["items"]
            assert items[0]["uploaded"] is False
        try:
            urllib.request.urlopen(base + "/../pyproject.toml")
            raise AssertionError("expected 404")
        except urllib.error.HTTPError as err:
            assert err.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_app_shell_describes_the_product_as_leakage_intelligence() -> None:
    index = (pathlib.Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
    assert "revenue leakage intelligence" in index
    assert "stockout revenue intelligence" not in index


def test_preflight_allows_a_page_on_the_internet_to_reach_a_local_server() -> None:
    store = DatasetStore()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store, None))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/v1/datasets", method="OPTIONS")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 204
            assert resp.headers["Access-Control-Allow-Origin"] == "*"
            assert resp.headers["Access-Control-Allow-Private-Network"] == "true"
    finally:
        server.shutdown()
        server.server_close()
