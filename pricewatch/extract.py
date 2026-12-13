"""Fetch a product page and read its current price.

Most online shops embed the price in machine-readable form so that search
engines can show it: schema.org JSON-LD, Open Graph / product meta tags, or
microdata. We try those in that order, so one reader covers most shops. For a
page where that fails, an item can give a CSS `selector` for the price.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from bs4 import BeautifulSoup
from curl_cffi import requests

PRODUCT_TYPES = {"product", "productgroup", "individualproduct", "productmodel"}
OUT_OF_STOCK = ("outofstock", "soldout", "discontinued", "oos")
WAS_PRICE_TYPES = ("strikethrough", "listprice", "msrp", "srp")
BOT_CHECK_MARKERS = (
    "captcha",
    "cf-chl",
    "are you a robot",
    "are you a human",
    "unusual traffic",
    "px-captcha",
    "request unsuccessful",
)
CURRENCY_SIGNS = {
    "£": "GBP",
    "€": "EUR",
    "$": "USD",
    "¥": "JPY",
    "₹": "INR",
}


class ExtractError(Exception):
    """The page could not be fetched, or no price was found on it.

    retry_in_browser marks failures a real browser might get past: a bot check,
    or a page whose price only appears once its scripts have run.
    """

    def __init__(self, message: str, *, retry_in_browser: bool = False):
        super().__init__(message)
        self.retry_in_browser = retry_in_browser


@dataclass
class PriceResult:
    price: float
    currency: str | None = None
    in_stock: bool | None = None
    was_price: float | None = None
    title: str | None = None
    source: str = ""


# --- fetching ---------------------------------------------------------------


def fetch_html(url: str, *, accept_language: str | None = None, timeout: int = 30) -> str:
    """Download a page, looking like a normal Chrome browser.

    curl_cffi copies Chrome's TLS and HTTP/2 fingerprint, which gets past the
    basic bot checks many shops use against scripts.
    """
    headers = {"Accept-Language": accept_language} if accept_language else None
    error: ExtractError | None = None
    for attempt in range(2):
        if attempt:
            time.sleep(5)
        try:
            resp = requests.get(
                url, impersonate="chrome", headers=headers, timeout=timeout, allow_redirects=True
            )
        except Exception as exc:  # curl_cffi raises its own error types
            error = ExtractError(f"network error: {exc}")
            continue
        status = resp.status_code
        if status >= 500 and not _looks_like_bot_check(resp.text):
            error = ExtractError(f"the site returned HTTP {status}")
            continue
        if status in (401, 403, 429) or (status >= 500 and _looks_like_bot_check(resp.text)):
            raise ExtractError(f"blocked by the site's bot protection (HTTP {status})", retry_in_browser=True)
        if status >= 400:
            raise ExtractError(f"the site returned HTTP {status}")
        return resp.text
    assert error is not None
    raise error


def _looks_like_bot_check(html: str) -> bool:
    lowered = html[:200_000].lower()
    return any(marker in lowered for marker in BOT_CHECK_MARKERS)


# --- extracting -------------------------------------------------------------


def extract_price(html: str, selector: str | None = None) -> PriceResult:
    soup = BeautifulSoup(html, "html.parser")
    title = _page_title(soup)

    if selector:
        el = soup.select_one(selector)
        if el is None:
            raise ExtractError(f"the selector {selector!r} matched nothing on the page", retry_in_browser=True)
        raw = el.get("content") or el.get_text(" ", strip=True)
        price = parse_price(raw)
        if price is None:
            raise ExtractError(f"the selector {selector!r} matched {raw[:60]!r}, which isn't a price")
        currency = currency_from_text(raw) or _meta(soup, "product:price:currency", "og:price:currency")
        return PriceResult(price, currency=currency, title=title, source="selector")

    for finder in (_from_jsonld, _from_meta, _from_microdata):
        result = finder(soup)
        if result is not None:
            result.title = result.title or title
            return result

    if _looks_like_bot_check(html):
        raise ExtractError("got a bot-check page instead of the product", retry_in_browser=True)
    raise ExtractError("no price found on the page; add a `selector` for this site", retry_in_browser=True)


def _from_jsonld(soup: BeautifulSoup) -> PriceResult | None:
    for node in _jsonld_nodes(soup):
        if not _types(node) & PRODUCT_TYPES:
            continue
        result = _best_offer(_offers_of(node))
        if result is not None:
            result.title = _text(node.get("name"))
            result.source = "json-ld"
            return result
    return None


def _jsonld_nodes(soup: BeautifulSoup):
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        raw = (tag.string or tag.get_text() or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw, strict=False)
        except json.JSONDecodeError:
            continue
        yield from _walk(data)


def _walk(node):
    if isinstance(node, list):
        for child in node:
            yield from _walk(child)
    elif isinstance(node, dict):
        yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from _walk(value)


def _types(node: dict) -> set[str]:
    raw = node.get("@type", [])
    if not isinstance(raw, list):
        raw = [raw]
    # "Product", "schema:Product" and "https://schema.org/Product" all count.
    return {re.split(r"[/:]", str(t))[-1].lower() for t in raw}


def _offers_of(product: dict) -> list[dict]:
    offers: list[dict] = []

    def add(value):
        if isinstance(value, list):
            for v in value:
                add(v)
        elif isinstance(value, dict):
            offers.append(value)
            if "offers" in value:  # AggregateOffer listing its offers
                add(value["offers"])

    add(product.get("offers"))
    for variant in _as_list(product.get("hasVariant")):
        if isinstance(variant, dict):
            add(variant.get("offers"))
    return offers


def _read_offer(offer: dict) -> PriceResult | None:
    currency = _text(offer.get("priceCurrency"))
    price = _num(offer.get("price"))
    if price is None:
        price = _num(offer.get("lowPrice"))
    was = None
    for spec in _as_list(offer.get("priceSpecification")):
        if not isinstance(spec, dict):
            continue
        amount = _num(spec.get("price"))
        if amount is None:
            continue
        kind = str(spec.get("priceType", "")).lower()
        if any(k in kind for k in WAS_PRICE_TYPES):
            was = amount
        elif price is None:
            price = amount
            currency = currency or _text(spec.get("priceCurrency"))
    if price is None or price <= 0:  # 0 is usually a placeholder, not a real price
        return None
    return PriceResult(
        price,
        currency=currency,
        in_stock=_in_stock(offer.get("availability")),
        was_price=was if was and was > price else None,
    )


def _best_offer(offers: list[dict]) -> PriceResult | None:
    results = [r for r in map(_read_offer, offers) if r is not None]
    if not results:
        return None
    buyable = [r for r in results if r.in_stock is not False]
    return min(buyable or results, key=lambda r: r.price)


def _from_meta(soup: BeautifulSoup) -> PriceResult | None:
    raw = _meta(soup, "product:sale_price:amount", "product:price:amount", "og:price:amount")
    price = _num(raw)
    if price is None or price <= 0:
        return None
    return PriceResult(
        price,
        currency=_meta(soup, "product:sale_price:currency", "product:price:currency", "og:price:currency"),
        in_stock=_in_stock(_meta(soup, "product:availability", "og:availability")),
        source="meta",
    )


def _from_microdata(soup: BeautifulSoup) -> PriceResult | None:
    el = soup.find(attrs={"itemprop": "price"})
    if el is None:
        return None
    raw = el.get("content") or el.get_text(" ", strip=True)
    price = _num(raw)
    if price is None or price <= 0:
        return None
    cur = soup.find(attrs={"itemprop": "priceCurrency"})
    avail = soup.find(attrs={"itemprop": "availability"})
    return PriceResult(
        price,
        currency=(cur.get("content") or cur.get_text(strip=True)) if cur else currency_from_text(raw),
        in_stock=_in_stock((avail.get("href") or avail.get("content")) if avail else None),
        source="microdata",
    )


# --- helpers ----------------------------------------------------------------


def _meta(soup: BeautifulSoup, *names: str) -> str | None:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def _page_title(soup: BeautifulSoup) -> str | None:
    og = _meta(soup, "og:title")
    if og:
        return og
    return soup.title.get_text(strip=True) if soup.title else None


def _in_stock(value) -> bool | None:
    if not value:
        return None
    text = str(value).lower().replace(" ", "").replace("_", "")
    return not any(marker in text for marker in OUT_OF_STOCK)


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text(value) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _num(value) -> float | None:
    """Read a machine-formatted price (JSON-LD / meta), falling back to parse_price."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    return parse_price(text)


_NUMBER = re.compile(r"\d[\d.,'\s  ]*")


def parse_price(text) -> float | None:
    """Turn price text such as '£1,234.56', '1.234,56 €' or '12,5' into a float."""
    if text is None:
        return None
    match = _NUMBER.search(str(text))
    if not match:
        return None
    token = re.sub(r"[\s  ']", "", match.group()).rstrip(".,")
    if "," in token and "." in token:
        # Whichever separator comes last is the decimal point.
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        whole, _, rest = token.rpartition(",")
        if token.count(",") == 1 and len(rest) in (1, 2):
            token = f"{whole}.{rest}"
        else:
            token = token.replace(",", "")
    elif token.count(".") > 1 or (token.count(".") == 1 and len(token.split(".")[1]) == 3):
        token = token.replace(".", "")  # 1.234 or 1.234.567: thousands separators
    try:
        return float(token)
    except ValueError:
        return None


def currency_from_text(text) -> str | None:
    if not text:
        return None
    text = str(text)
    code = re.search(r"\b(GBP|USD|EUR|CAD|AUD|NZD|JPY|INR|CHF|SEK|NOK|DKK|PLN)\b", text)
    if code:
        return code.group(1)
    for sign, currency in CURRENCY_SIGNS.items():
        if sign in text:
            return currency
    return None
