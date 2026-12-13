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
        status, body = self.pages.get(self.path, (404, "not found"))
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
        "settings: {request_delay_seconds: 0, failure_alert_after: 1}\n"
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
