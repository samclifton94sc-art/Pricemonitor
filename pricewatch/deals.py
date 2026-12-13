"""Decide whether a price is a deal worth a notification."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from .config import Item, Settings
from .store import Observation

SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€", "AUD": "A$", "CAD": "C$", "NZD": "NZ$", "JPY": "¥", "INR": "₹"}


def money(amount: float | None, currency: str | None = None) -> str:
    if amount is None:
        return "–"
    symbol = SYMBOLS.get((currency or "").upper())
    if symbol:
        return f"{symbol}{amount:,.2f}"
    return f"{amount:,.2f} {currency}" if currency else f"{amount:,.2f}"


@dataclass
class Stats:
    usual: float | None  # median of each day's lowest in-stock price
    low: float | None  # lowest in-stock price seen
    days: int  # number of days with a price


def item_stats(history: list[Observation], item_id: str, now: datetime, window_days: int) -> Stats:
    since = now - timedelta(days=window_days)
    daily: dict = {}
    for o in history:
        if o.item != item_id or o.checked_at < since or o.in_stock is False:
            continue
        day = o.checked_at.date()
        daily[day] = min(daily.get(day, o.price), o.price)
    if not daily:
        return Stats(None, None, 0)
    prices = list(daily.values())
    return Stats(usual=median(prices), low=min(prices), days=len(prices))


def deal_reasons(price: float, currency: str | None, item: Item, stats: Stats, settings: Settings) -> list[str]:
    """Why this price is a deal; empty if it isn't one."""
    reasons = []
    if item.target is not None and price <= item.target + 1e-9:
        reasons.append(f"at or below your target of {money(item.target, currency)}")
    if stats.days >= settings.min_history_days:
        if stats.usual and price <= stats.usual * (1 - item.drop_percent / 100) + 1e-9:
            percent = round((1 - price / stats.usual) * 100)
            reasons.append(f"{percent}% below its usual {money(stats.usual, currency)}")
        if stats.low is not None and price <= stats.low * (1 - settings.new_low_margin_percent / 100) + 1e-9:
            reasons.append(
                f"lowest price in {settings.history_days} days (previous low {money(stats.low, currency)})"
            )
    return reasons


def is_new_alert(state: dict, item_id: str, price: float) -> bool:
    """True unless we already told the user about this deal at this price or lower."""
    previous = state["alerts"].get(item_id)
    return previous is None or price < previous["price"] - 0.005


def record_alert(state: dict, item_id: str, price: float, now: datetime) -> None:
    state["alerts"][item_id] = {"price": price, "at": now.isoformat(timespec="seconds")}


def clear_alert(state: dict, item_id: str) -> None:
    """The deal is over, so the next one should be announced again."""
    state["alerts"].pop(item_id, None)
