"""One price check: read every item's pages, record prices, send deal alerts."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlparse

from .config import Config, Item
from .deals import clear_alert, deal_reasons, is_new_alert, item_stats, money, record_alert
from .extract import ExtractError, PriceResult, extract_price, fetch_html
from .notify import Notifier
from .report import ItemRow, write_summary
from .store import Observation, append_history, load_history, load_state, save_state

Fetcher = Callable[..., str]


class Browser(Protocol):
    def fetch(self, url: str, selector: str | None = None) -> str: ...


@dataclass
class ItemOutcome:
    item: Item
    best: PriceResult | None = None
    best_url: str | None = None
    reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    out_of_stock: bool = False


def shop_name(url: str) -> str:
    host = urlparse(url).hostname or url
    return host.removeprefix("www.")


def run_check(
    config: Config,
    data_dir: Path,
    *,
    notifier: Notifier | None,
    fetch: Fetcher = fetch_html,
    browser: Browser | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Returns a process exit code. Pages that fail don't fail the run: they are reported
    in data/summary.md and, after a few failed checks in a row, on your phone."""
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    settings = config.settings
    history_path, state_path = data_dir / "history.csv", data_dir / "state.json"
    history = load_history(history_path)
    state = load_state(state_path)
    _prune_state(state, config)

    if not config.items:
        print("No items in items.yaml yet. Add some, then run again.")
        return 0

    observations: list[Observation] = []
    outcomes: list[ItemOutcome] = []
    pages_read = pages_failed = 0
    first_request = True

    for item in config.items:
        outcome = ItemOutcome(item)
        outcomes.append(outcome)
        found: list[tuple[str, PriceResult]] = []
        for source in item.sources:
            if not first_request:
                sleep(settings.request_delay_seconds)
            first_request = False
            try:
                result, via = read_page(source.url, source.selector, fetch, browser,
                                        settings.accept_language, item.name)
            except ExtractError as exc:
                pages_failed += 1
                outcome.errors.append(f"{shop_name(source.url)}: {exc}")
                print(f"  ✗ {item.name} @ {shop_name(source.url)}: {exc}")
                _note_failure(state, item, source.url, str(exc), settings.failure_alert_after,
                              notifier, dry_run)
                continue
            pages_read += 1
            state["failures"].pop(source.url, None)
            found.append((source.url, result))
            observations.append(Observation(now, item.id, source.url, result.price,
                                             result.currency, result.in_stock))
            stock = "" if result.in_stock is not False else " (out of stock)"
            print(f"  ✓ {item.name} @ {shop_name(source.url)}{via}: "
                  f"{money(result.price, result.currency)}{stock}")

        buyable = [(url, r) for url, r in found if r.in_stock is not False]
        if not buyable:
            outcome.out_of_stock = bool(found)
            continue  # nothing to judge; leave any earlier alert as it is
        outcome.best_url, outcome.best = min(buyable, key=lambda pair: pair[1].price)

        stats = item_stats(history, item.id, now, settings.history_days)
        outcome.reasons = deal_reasons(outcome.best.price, outcome.best.currency, item, stats, settings)
        if not outcome.reasons:
            clear_alert(state, item.id)
        elif is_new_alert(state, item.id, outcome.best.price):
            _send_deal(outcome, state, notifier, dry_run, now)

    if dry_run:
        print("\nDry run: nothing saved, no notifications sent.")
    else:
        append_history(history_path, observations)
        save_state(state_path, state)
        rows = _report_rows(outcomes, history + observations, now, settings.history_days)
        write_summary(data_dir / "summary.md", rows, now, settings.history_days)

    print(f"\nRead {pages_read} page(s), {pages_failed} failed.")
    return 0


def read_page(url: str, selector: str | None, fetch: Fetcher, browser: Browser | None,
              accept_language: str | None, label: str) -> tuple[PriceResult, str]:
    """Read a price with a plain download, retrying in Chrome if that's blocked."""
    try:
        return extract_price(fetch(url, accept_language=accept_language), selector), ""
    except ExtractError as exc:
        if browser is None or not exc.retry_in_browser:
            raise
        print(f"  … {label} @ {shop_name(url)}: {exc}; trying Chrome")
        try:
            return extract_price(browser.fetch(url, selector), selector), " (via Chrome)"
        except ExtractError as browser_exc:
            raise ExtractError(f"{exc}; in Chrome: {browser_exc}") from None


def _send_deal(outcome: ItemOutcome, state: dict, notifier: Notifier | None,
               dry_run: bool, now: datetime) -> None:
    best, item = outcome.best, outcome.item
    assert best is not None and outcome.best_url is not None
    title = f"Deal: {item.name} {money(best.price, best.currency)}"
    lines = [reason[0].upper() + reason[1:] for reason in outcome.reasons]
    if best.was_price:
        lines.append(f"Shop's was-price: {money(best.was_price, best.currency)}")
    lines.append(f"At {shop_name(outcome.best_url)}")
    message = "\n".join(lines)
    print(f"  ★ {title}: {'; '.join(outcome.reasons)}")
    if dry_run:
        return
    if notifier is None:
        print("    (NTFY_TOPIC isn't set, so no notification was sent)")
        return
    if notifier.send(title, message, click=outcome.best_url, tags=("moneybag",), priority=4):
        record_alert(state, item.id, best.price, now)


def _note_failure(state: dict, item: Item, url: str, error: str, alert_after: int,
                  notifier: Notifier | None, dry_run: bool) -> None:
    entry = state["failures"].setdefault(url, {"count": 0, "warned": False})
    entry["count"] += 1
    entry["error"] = error
    if entry["warned"] or entry["count"] < alert_after or dry_run or notifier is None:
        return
    message = (f"{shop_name(url)}: {error}\n"
               f"Failed {entry['count']} checks in a row. Check the link, or add a `selector`.")
    if notifier.send(f"Can't read price: {item.name}", message, click=url, tags=("warning",), priority=2):
        entry["warned"] = True


def _prune_state(state: dict, config: Config) -> None:
    """Forget alerts and failures for items or links removed from items.yaml."""
    ids = {item.id for item in config.items}
    urls = {source.url for item in config.items for source in item.sources}
    state["alerts"] = {k: v for k, v in state["alerts"].items() if k in ids}
    state["failures"] = {k: v for k, v in state["failures"].items() if k in urls}


def _report_rows(outcomes: list[ItemOutcome], history: list[Observation],
                 now: datetime, window_days: int) -> list[ItemRow]:
    rows = []
    for o in outcomes:
        stats = item_stats(history, o.item.id, now, window_days)
        currency = o.best.currency if o.best else next(
            (h.currency for h in reversed(history) if h.item == o.item.id and h.currency), None)
        if o.best:
            status = "deal: " + "; ".join(o.reasons) if o.reasons else ""
        elif o.out_of_stock:
            status = "out of stock"
        else:
            status = "couldn't read: " + "; ".join(o.errors)
        rows.append(ItemRow(
            name=o.item.name,
            price=o.best.price if o.best else None,
            currency=currency,
            url=o.best_url or o.item.sources[0].url,
            usual=stats.usual,
            low=stats.low,
            target=o.item.target,
            status=status,
            is_deal=bool(o.reasons),
        ))
    return rows
