"""data/summary.md: a table of current prices you can read on GitHub."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .deals import money


@dataclass
class ItemRow:
    name: str
    price: float | None
    currency: str | None
    url: str
    usual: float | None
    low: float | None
    target: float | None
    status: str
    is_deal: bool


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def write_summary(path: Path, rows: list[ItemRow], now: datetime, window_days: int) -> None:
    rows = sorted(rows, key=lambda r: (not r.is_deal, r.name.lower()))
    lines = [
        "# Prices",
        "",
        f"Last checked {now.strftime('%d %b %Y, %H:%M')} UTC. "
        f"Usual is the median price over the last {window_days} days.",
        "",
        "| Item | Now | Usual | Lowest | Target | Shop | Notes |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        now_price = money(r.price, r.currency) + (" 🔥" if r.is_deal else "")
        shop = (urlparse(r.url).hostname or "link").removeprefix("www.")
        lines.append(
            f"| {_cell(r.name)} | {now_price} | {money(r.usual, r.currency)} | {money(r.low, r.currency)} "
            f"| {money(r.target, r.currency)} | [{shop}]({r.url}) | {_cell(r.status)} |"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
