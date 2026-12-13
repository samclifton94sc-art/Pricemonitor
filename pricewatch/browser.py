"""Fallback for pages a plain download can't read: load them in real Chrome.

Some shops refuse requests that don't come from a browser, or only show the
price after the page's scripts have run. For those, the check retries the page
in Google Chrome, driven by Patchright (a Playwright build that doesn't
announce itself as automation). Chrome starts the first time it's needed and is
reused for the rest of the run.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time

from .extract import ExtractError, _looks_like_bot_check, extract_price


def browser_available() -> bool:
    try:
        import patchright  # noqa: F401
    except ImportError:
        return False
    return True


class BrowserFetcher:
    def __init__(self, accept_language: str | None = None, wait_seconds: float = 25):
        first_language = (accept_language or "").split(",")[0].split(";")[0].strip()
        self.locale = first_language or None
        self.wait_seconds = wait_seconds
        self._playwright = None
        self._context = None
        self._profile: str | None = None

    def _start(self) -> None:
        from patchright.sync_api import sync_playwright

        self._profile = tempfile.mkdtemp(prefix="pricewatch-chrome-")
        self._playwright = sync_playwright().start()
        options: dict = {
            "user_data_dir": self._profile,
            # A visible window is harder to tell from a person than headless mode.
            # On GitHub it opens on a virtual display (xvfb-run); with no display, headless.
            "headless": not os.environ.get("DISPLAY"),
            "no_viewport": True,
        }
        if self.locale:
            options["locale"] = self.locale
        chrome_path = os.environ.get("PRICEWATCH_CHROME_PATH")
        if chrome_path:
            options["executable_path"] = chrome_path
        else:
            options["channel"] = "chrome"
        self._context = self._playwright.chromium.launch_persistent_context(**options)

    def fetch(self, url: str, selector: str | None = None) -> str:
        """Load the page and wait (up to wait_seconds) for a price to appear."""
        if self._context is None:
            try:
                self._start()
            except Exception as exc:
                self.close()
                raise ExtractError(f"couldn't start Chrome: {_first_line(exc)}") from None
        page = self._context.new_page()
        try:
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            except Exception as exc:
                raise ExtractError(f"Chrome couldn't load the page: {_first_line(exc)}") from None
            deadline = time.monotonic() + self.wait_seconds
            html = ""
            while True:
                try:
                    html = page.content()
                    extract_price(html, selector)
                    return html
                except ExtractError:
                    pass  # no price yet: still loading, or a bot check that may clear itself
                except Exception:
                    pass  # mid-navigation, e.g. a bot check redirecting to the real page
                if time.monotonic() >= deadline:
                    break
                page.wait_for_timeout(1500)
            status = response.status if response else None
            if (status is not None and status >= 400) or _looks_like_bot_check(html):
                detail = f" (HTTP {status})" if status else ""
                raise ExtractError(f"blocked even in a real browser{detail}")
            return html  # extract_price will say what's missing
        finally:
            page.close()

    def close(self) -> None:
        for closer in (lambda: self._context and self._context.close(),
                       lambda: self._playwright and self._playwright.stop()):
            try:
                closer()
            except Exception:
                pass
        self._context = self._playwright = None
        if self._profile:
            shutil.rmtree(self._profile, ignore_errors=True)
            self._profile = None


def _first_line(exc: Exception) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__
