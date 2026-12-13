"""Price history (data/history.csv) and alert bookkeeping (data/state.json)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

FIELDS = ["checked_at", "item", "url", "price", "currency", "in_stock"]
_STOCK_OUT = {True: "yes", False: "no", None: ""}
_STOCK_IN = {"yes": True, "no": False}


@dataclass
class Observation:
    checked_at: datetime
    item: str
    url: str
    price: float
    currency: str | None
    in_stock: bool | None


def load_history(path: Path) -> list[Observation]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return [
            Observation(
                checked_at=datetime.fromisoformat(row["checked_at"]),
                item=row["item"],
                url=row["url"],
                price=float(row["price"]),
                currency=row["currency"] or None,
                in_stock=_STOCK_IN.get(row["in_stock"]),
            )
            for row in csv.DictReader(f)
        ]


def append_history(path: Path, observations: list[Observation]) -> None:
    if not observations:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(FIELDS)
        for o in observations:
            writer.writerow(
                [
                    o.checked_at.isoformat(timespec="seconds"),
                    o.item,
                    o.url,
                    f"{o.price:.2f}",
                    o.currency or "",
                    _STOCK_OUT[o.in_stock],
                ]
            )


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"alerts": {}, "failures": {}}
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("alerts", {})
    state.setdefault("failures", {})
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
