"""Command line: python -m pricewatch {check,try,test-notify}"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .check import run_check, shop_name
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
    sub.add_parser("test-notify", parents=[common], help="send a test notification to your phone")
    args = parser.parse_args(argv)

    if args.command == "try":
        return _try(args.url, args.selector, _settings_or_default(args.config))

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

    return run_check(config, Path(args.data), notifier=notifier, dry_run=args.dry_run)


def _settings_or_default(path: str) -> Settings:
    try:
        return load_config(path).settings
    except ConfigError:
        return Settings()


def _try(url: str, selector: str | None, settings: Settings) -> int:
    try:
        result = extract_price(fetch_html(url, accept_language=settings.accept_language), selector)
    except ExtractError as exc:
        print(f"{shop_name(url)}: {exc}", file=sys.stderr)
        return 1
    stock = {True: "yes", False: "no", None: "unknown"}[result.in_stock]
    print(f"Title:    {result.title or '?'}")
    print(f"Price:    {money(result.price, result.currency)}   (found in {result.source})")
    print(f"In stock: {stock}")
    if result.was_price:
        print(f"Was:      {money(result.was_price, result.currency)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
