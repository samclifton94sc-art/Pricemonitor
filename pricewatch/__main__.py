"""Command line: python -m pricewatch {check,try,test-notify}"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .browser import BrowserFetcher, browser_available
from .check import read_page, run_check, shop_name
from .config import ConfigError, Settings, load_config
from .deals import money
from .extract import ExtractError, extract_price, fetch_html
from .notify import notifier_from_env


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="items.yaml", help="item list (default: items.yaml)")
    common.add_argument("--data", default="data", help="where history is kept (default: data/)")

    parser = argparse.ArgumentParser(prog="pricewatch", description="Watch prices and get told about deals.")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", parents=[common], help="check every item, save prices, send deal alerts")
    check.add_argument("--dry-run", action="store_true", help="print what would happen; save and send nothing")
    trial = sub.add_parser("try", parents=[common], help="show the price found on one product page")
    trial.add_argument("url")
    trial.add_argument("--selector", help="CSS selector for the price, if the automatic reader misses it")
    trial.add_argument("--browser", action="store_true", help="go straight to Chrome")
    sub.add_parser("test-notify", parents=[common], help="send a test notification to your phone")
    args = parser.parse_args(argv)

    if args.command == "try":
        return _try(args.url, args.selector, _settings_or_default(args.config), args.browser)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Problem in {args.config}: {exc}", file=sys.stderr)
        return 2
    notifier = notifier_from_env(config.settings.ntfy_server)

    if args.command == "test-notify":
        if notifier is None:
            print("Set NTFY_TOPIC first (your ntfy topic name).", file=sys.stderr)
            return 2
        ok = notifier.send("Price monitor is set up", "Deal alerts will arrive here.", tags=("white_check_mark",))
        print("Sent." if ok else "Sending failed.")
        return 0 if ok else 1

    browser = _make_browser(config.settings)
    try:
        return run_check(config, Path(args.data), notifier=notifier, browser=browser, dry_run=args.dry_run)
    finally:
        if browser:
            browser.close()


def _make_browser(settings: Settings, force: bool = False) -> BrowserFetcher | None:
    if not (settings.browser_fallback or force):
        return None
    if not browser_available():
        print("(Chrome fallback is off: install requirements.txt to turn it on.)")
        return None
    return BrowserFetcher(accept_language=settings.accept_language)


def _settings_or_default(path: str) -> Settings:
    try:
        return load_config(path).settings
    except ConfigError:
        return Settings()


def _try(url: str, selector: str | None, settings: Settings, force_browser: bool) -> int:
    browser = _make_browser(settings, force=force_browser)
    if force_browser and browser is None:
        print("Chrome isn't available: install requirements.txt first.", file=sys.stderr)
        return 2
    try:
        if force_browser:
            result, via = extract_price(browser.fetch(url, selector), selector), " via Chrome"
        else:
            result, via = read_page(url, selector, fetch_html, browser, settings.accept_language, "page")
    except ExtractError as exc:
        print(f"{shop_name(url)}: {exc}", file=sys.stderr)
        return 1
    finally:
        if browser:
            browser.close()
    stock = {True: "yes", False: "no", None: "unknown"}[result.in_stock]
    print(f"Title:    {result.title or '?'}")
    print(f"Price:    {money(result.price, result.currency)}   (found in {result.source}{via})")
    print(f"In stock: {stock}")
    if result.was_price:
        print(f"Was:      {money(result.was_price, result.currency)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
