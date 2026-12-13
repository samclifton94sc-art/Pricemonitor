"""End to end over real HTTP: a local fake shop and a local fake ntfy server."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


class Handler(BaseHTTPRequestHandler):
    pages: dict = {}
    posts: list = []

    def do_GET(self):
        page = self.pages.get(self.path, (404, "not found"))
        status, body = page(self) if callable(page) else page
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.posts.append(json.loads(self.rfile.read(length)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    Handler.pages, Handler.posts = {}, []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", Handler
    httpd.shutdown()


def cli(*args, cwd, env_extra=None):
    env = {**os.environ, "PYTHONPATH": str(ROOT), **(env_extra or {})}
    return subprocess.run([sys.executable, "-m", "pricewatch", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=120)


def test_check_and_try_over_http(server, tmp_path):
    base, handler = server
    ld = {"@type": "Product", "name": "Kettle", "offers": {"price": "19.99", "priceCurrency": "EUR",
                                                           "availability": "InStock"}}
    handler.pages = {
        "/kettle": (200, f'<script type="application/ld+json">{json.dumps(ld)}</script>'),
        "/blocked": (403, "<html>Access denied. captcha</html>"),
    }
    (tmp_path / "items.yaml").write_text(
        "settings: {request_delay_seconds: 0, failure_alert_after: 1, browser_fallback: false}\n"
        f"items:\n  - name: Kettle\n    url: {base}/kettle\n    target: 20\n"
        f"  - name: Toaster\n    url: {base}/blocked\n"
    )
    result = cli("check", cwd=tmp_path, env_extra={"NTFY_TOPIC": "test-topic", "NTFY_SERVER": base})
    assert result.returncode == 0, result.stderr
    assert "✓ Kettle @ 127.0.0.1: €19.99" in result.stdout
    assert "blocked by the site's bot protection (HTTP 403)" in result.stdout

    titles = [p["title"] for p in handler.posts]
    assert titles == ["Deal: Kettle €19.99", "Can't read price: Toaster"]
    deal = handler.posts[0]
    assert deal["topic"] == "test-topic" and deal["click"] == f"{base}/kettle"
    assert "€20.00" in deal["message"]
    assert (tmp_path / "data" / "history.csv").read_text().count("\n") == 2  # header + 1 price

    shown = cli("try", f"{base}/kettle", cwd=tmp_path)
    assert shown.returncode == 0 and "Price:    €19.99   (found in json-ld)" in shown.stdout


def test_bot_check_page_is_retried_in_chrome(server, tmp_path):
    """A plain download gets a 403 bot check that only a browser running its script can pass."""
    pytest.importorskip("patchright")
    if not Path("/opt/google/chrome/chrome").exists() and not os.environ.get("PRICEWATCH_CHROME_PATH"):
        pytest.skip("Google Chrome isn't installed")
    base, handler = server
    ld = {"@type": "Product", "name": "Protein", "offers": {"price": "74.99", "priceCurrency": "AUD",
                                                            "availability": "InStock"}}
    challenge = ("<html><body>Checking your browser before you continue (captcha)"
                 "<script>document.cookie = 'passed=1; path=/'; setTimeout(() => location.reload(), 300);"
                 "</script></body></html>")

    def guarded(request):
        if "passed=1" in (request.headers.get("Cookie") or ""):
            return 200, f'<script type="application/ld+json">{json.dumps(ld)}</script>'
        return 403, challenge

    handler.pages = {"/protein": guarded}
    (tmp_path / "items.yaml").write_text(
        "settings: {request_delay_seconds: 0, accept_language: 'en-AU,en;q=0.9'}\n"
        f"items:\n  - name: Protein\n    url: {base}/protein\n"
    )
    result = cli("check", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "blocked by the site's bot protection (HTTP 403); trying Chrome" in result.stdout
    assert "✓ Protein @ 127.0.0.1 (via Chrome): A$74.99" in result.stdout
    assert "74.99" in (tmp_path / "data" / "history.csv").read_text()
