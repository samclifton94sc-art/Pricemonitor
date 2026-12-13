"""Read items.yaml: the things to watch and the rules for what counts as a deal."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml


class ConfigError(Exception):
    pass


@dataclass
class Settings:
    # How far back to look when working out an item's usual and lowest price.
    history_days: int = 90
    # Alert when the price is this many percent below its usual (median) price.
    drop_percent: float = 15.0
    # Alert on a new lowest price only if it beats the old low by this many percent.
    new_low_margin_percent: float = 2.0
    # Days of price history needed before the "usual price" and "lowest" rules apply.
    min_history_days: int = 7
    # Send a warning after this many failed checks in a row for one link.
    failure_alert_after: int = 3
    # Pause between page loads, to be polite and avoid tripping rate limits.
    request_delay_seconds: float = 3.0
    # Sent as the Accept-Language header, e.g. "en-GB,en;q=0.9". Empty: browser default.
    accept_language: str | None = None
    # Retry pages that block plain downloads (or hide the price) in real Chrome.
    browser_fallback: bool = True
    ntfy_server: str = "https://ntfy.sh"


@dataclass
class Source:
    url: str
    selector: str | None = None


@dataclass
class Item:
    id: str
    name: str
    sources: list[Source]
    target: float | None = None
    drop_percent: float = 15.0


@dataclass
class Config:
    settings: Settings
    items: list[Item] = field(default_factory=list)


ITEM_KEYS = {"id", "name", "url", "urls", "selector", "target", "drop_percent"}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "item"


def load_config(path: str | Path) -> Config:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"{path} not found")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} isn't valid YAML: {exc}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} should have `settings:` and `items:` sections")

    settings = _load_settings(raw.get("settings") or {})
    items = [_load_item(entry, i, settings) for i, entry in enumerate(raw.get("items") or [], 1)]

    seen: set[str] = set()
    for item in items:
        if item.id in seen:
            raise ConfigError(f"two items share the id {item.id!r}; give one of them a different name or `id`")
        seen.add(item.id)
    return Config(settings=settings, items=items)


def _load_settings(raw: dict) -> Settings:
    if not isinstance(raw, dict):
        raise ConfigError("`settings` should be a mapping")
    known = {f.name: f for f in fields(Settings)}
    unknown = set(raw) - set(known)
    if unknown:
        raise ConfigError(f"unknown setting(s): {', '.join(sorted(unknown))}")
    values = {}
    for key, value in raw.items():
        default = getattr(Settings, key)
        if value is None:
            values[key] = default
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise ConfigError(f"setting `{key}` should be true or false, not {value!r}")
            values[key] = value
        elif isinstance(default, (int, float)):
            try:
                values[key] = type(default)(value)
            except (TypeError, ValueError):
                raise ConfigError(f"setting `{key}` should be a number, not {value!r}") from None
        else:
            values[key] = str(value)
    return Settings(**values)


def _load_item(entry, position: int, settings: Settings) -> Item:
    where = f"item {position}"
    if not isinstance(entry, dict):
        raise ConfigError(f"{where} should be a mapping with at least `name` and `url`")
    unknown = set(entry) - ITEM_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    name = str(entry.get("name") or "").strip()
    if not name:
        raise ConfigError(f"{where} has no `name`")
    where = f"item {name!r}"

    default_selector = entry.get("selector")
    raw_urls = []
    if entry.get("url"):
        raw_urls.append(entry["url"])
    raw_urls.extend(entry.get("urls") or [])
    if not raw_urls:
        raise ConfigError(f"{where} has no `url` or `urls`")

    sources = []
    for raw in raw_urls:
        if isinstance(raw, str):
            url, selector = raw, default_selector
        elif isinstance(raw, dict) and raw.get("url"):
            url, selector = raw["url"], raw.get("selector", default_selector)
        else:
            raise ConfigError(f"{where}: each entry in `urls` should be a link or {{url: ..., selector: ...}}")
        url = str(url).strip()
        if not url.startswith(("http://", "https://")):
            raise ConfigError(f"{where}: {url!r} isn't a web link")
        sources.append(Source(url=url, selector=selector))

    drop = _number(entry.get("drop_percent"), where, "drop_percent")
    return Item(
        id=str(entry.get("id") or slugify(name)),
        name=name,
        sources=sources,
        target=_number(entry.get("target"), where, "target"),
        drop_percent=settings.drop_percent if drop is None else drop,
    )


def _number(value, where: str, key: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().lstrip("£$€¥₹").replace(",", "")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{where}: `{key}` should be a number, not {value!r}") from None
