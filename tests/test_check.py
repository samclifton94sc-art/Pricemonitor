import json
from datetime import datetime, timedelta, timezone

import pytest

from pricewatch.check import read_page, run_check
from pricewatch.config import ConfigError, load_config
from pricewatch.extract import ExtractError
from pricewatch.store import load_history, load_state

START = datetime(2026, 1, 1, 7, 0, tzinfo=timezone.utc)


def product_page(price, in_stock=True):
    data = {"@type": "Product", "name": "x", "offers": {
        "price": price, "priceCurrency": "GBP",
        "availability": "InStock" if in_stock else "OutOfStock"}}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


class FakeShop:
    """Stands in for the web: url -> page html, or an exception to raise."""

    def __init__(self):
        self.pages = {}

    def set(self, url, price=None, in_stock=True, error=None):
        self.pages[url] = error or product_page(price, in_stock)

    def __call__(self, url, accept_language=None):
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page


class FakeNotifier:
    def __init__(self):
        self.sent = []
        self.working = True

    def send(self, title, message, *, click=None, tags=(), priority=3):
        if self.working:
            self.sent.append({"title": title, "message": message, "click": click})
        return self.working


@pytest.fixture
def env(tmp_path):
    def make(items_yaml):
        path = tmp_path / "items.yaml"
        path.write_text(items_yaml)
        return load_config(path)

    shop, notifier = FakeShop(), FakeNotifier()

    def run(config, day, dry_run=False):
        return run_check(config, tmp_path / "data", notifier=notifier, fetch=shop,
                         now=START + timedelta(days=day), dry_run=dry_run, sleep=lambda s: None)

    return make, shop, notifier, run, tmp_path / "data"


ONE_ITEM = """
settings: {drop_percent: 15, min_history_days: 7}
items:
  - name: Coffee beans
    url: https://shop.example/coffee
"""


def test_drop_below_usual_alerts_once_then_again_only_if_cheaper(env):
    make, shop, notifier, run, _ = env
    config = make(ONE_ITEM)
    url = "https://shop.example/coffee"

    shop.set(url, 10.00)
    for day in range(7):
        run(config, day)
    assert notifier.sent == []

    shop.set(url, 8.00)  # 20% below the usual £10
    run(config, 7)
    assert len(notifier.sent) == 1
    alert = notifier.sent[0]
    assert alert["title"] == "Deal: Coffee beans £8.00"
    assert "20% below its usual £10.00" in alert["message"]
    assert "Lowest price in 90 days" in alert["message"]
    assert alert["click"] == url

    run(config, 8)  # same price: no repeat
    assert len(notifier.sent) == 1

    shop.set(url, 7.50)  # cheaper still: tell me
    run(config, 9)
    assert len(notifier.sent) == 2

    shop.set(url, 10.00)  # deal over
    run(config, 10)
    shop.set(url, 8.00)  # new deal: announced again
    run(config, 11)
    assert len(notifier.sent) == 3


def test_no_usual_price_alerts_without_enough_history(env):
    make, shop, notifier, run, _ = env
    config = make(ONE_ITEM)
    shop.set("https://shop.example/coffee", 10.00)
    run(config, 0)
    shop.set("https://shop.example/coffee", 5.00)
    run(config, 1)
    assert notifier.sent == []


def test_target_price_alerts_from_the_first_check(env):
    make, shop, notifier, run, _ = env
    config = make(ONE_ITEM.replace("coffee\n", "coffee\n    target: 12\n"))
    shop.set("https://shop.example/coffee", 11.99)
    run(config, 0)
    assert len(notifier.sent) == 1
    assert "At or below your target of £12.00" in notifier.sent[0]["message"]


def test_small_wobble_is_not_a_new_low(env):
    make, shop, notifier, run, _ = env
    config = make(ONE_ITEM)
    shop.set("https://shop.example/coffee", 10.00)
    for day in range(10):
        run(config, day)
    shop.set("https://shop.example/coffee", 9.90)  # 1% under the low, 1% under usual
    run(config, 10)
    assert notifier.sent == []


def test_cheapest_in_stock_shop_wins(env):
    make, shop, notifier, run, data = env
    config = make("""
items:
  - name: Socks
    target: 6
    urls:
      - https://a.example/socks
      - https://b.example/socks
      - https://c.example/socks
""")
    shop.set("https://a.example/socks", 7.00)
    shop.set("https://b.example/socks", 4.00, in_stock=False)
    shop.set("https://c.example/socks", 5.50)
    run(config, 0)
    assert len(notifier.sent) == 1
    assert notifier.sent[0]["click"] == "https://c.example/socks"
    assert "At c.example" in notifier.sent[0]["message"]
    assert len(load_history(data / "history.csv")) == 3
    summary = (data / "summary.md").read_text()
    assert "£5.50 🔥" in summary and "[c.example](https://c.example/socks)" in summary


def test_failure_warning_sent_once_after_three_failures_and_reset_on_success(env):
    make, shop, notifier, run, data = env
    config = make(ONE_ITEM)
    url = "https://shop.example/coffee"
    shop.set(url, error=ExtractError("blocked by the site's bot protection (HTTP 403)"))
    assert run(config, 0) == 0  # a blocked shop doesn't fail the whole run
    run(config, 1)
    assert notifier.sent == []
    run(config, 2)
    assert [a["title"] for a in notifier.sent] == ["Can't read price: Coffee beans"]
    assert "bot protection" in notifier.sent[0]["message"]
    run(config, 3)
    assert len(notifier.sent) == 1
    assert "couldn't read" in (data / "summary.md").read_text()

    shop.set(url, 10.00)
    assert run(config, 4) == 0
    assert load_state(data / "state.json")["failures"] == {}


def test_failed_notification_is_retried_next_check(env):
    make, shop, notifier, run, _ = env
    config = make(ONE_ITEM.replace("coffee\n", "coffee\n    target: 12\n"))
    shop.set("https://shop.example/coffee", 11.00)
    notifier.working = False
    run(config, 0)
    notifier.working = True
    run(config, 1)
    assert len(notifier.sent) == 1


def test_dry_run_saves_and_sends_nothing(env):
    make, shop, notifier, run, data = env
    config = make(ONE_ITEM.replace("coffee\n", "coffee\n    target: 12\n"))
    shop.set("https://shop.example/coffee", 11.00)
    run(config, 0, dry_run=True)
    assert notifier.sent == []
    assert not data.exists()


def test_removed_items_are_forgotten_in_state(env):
    make, shop, notifier, run, data = env
    shop.set("https://shop.example/coffee", 11.00)
    run(make(ONE_ITEM.replace("coffee\n", "coffee\n    target: 12\n")), 0)
    assert "coffee-beans" in load_state(data / "state.json")["alerts"]
    shop.set("https://shop.example/tea", 3.00)
    run(make("items:\n  - name: Tea\n    url: https://shop.example/tea\n"), 1)
    assert load_state(data / "state.json")["alerts"] == {}


def test_empty_item_list_is_fine(env):
    make, shop, notifier, run, data = env
    assert run(make("items:\n"), 0) == 0


@pytest.mark.parametrize("yaml_text, message", [
    ("items:\n  - url: https://a.example\n", "has no `name`"),
    ("items:\n  - name: A\n", "no `url`"),
    ("items:\n  - name: A\n    url: a.example\n", "isn't a web link"),
    ("items:\n  - name: A\n    url: https://a.example\n    taget: 3\n", "unknown key"),
    ("items:\n  - name: A\n    url: https://a.example\n    target: cheap\n", "should be a number"),
    ("settings: {drop_precent: 10}\n", "unknown setting"),
    ("items:\n  - {name: A, url: 'https://a.example'}\n  - {name: a, url: 'https://b.example'}\n", "share the id"),
])
def test_config_errors(tmp_path, yaml_text, message):
    path = tmp_path / "items.yaml"
    path.write_text(yaml_text)
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_target_accepts_currency_text(tmp_path):
    path = tmp_path / "items.yaml"
    path.write_text("items:\n  - name: A\n    url: https://a.example\n    target: '£1,200'\n")
    assert load_config(path).items[0].target == 1200.0


class FakeBrowser:
    def __init__(self, page=None, error=None):
        self.page, self.error, self.calls = page, error, []

    def fetch(self, url, selector=None):
        self.calls.append(url)
        if self.error:
            raise self.error
        return self.page


def test_read_page_retries_blocked_pages_in_browser():
    def blocked(url, accept_language=None):
        raise ExtractError("blocked by the site's bot protection (HTTP 403)", retry_in_browser=True)

    browser = FakeBrowser(page=product_page(9.5))
    result, via = read_page("https://shop.example/x", None, blocked, browser, None, "X")
    assert (result.price, via, browser.calls) == (9.5, " (via Chrome)", ["https://shop.example/x"])

    browser = FakeBrowser(error=ExtractError("blocked even in a real browser (HTTP 403)"))
    with pytest.raises(ExtractError, match=r"HTTP 403\); in Chrome: blocked even in a real browser"):
        read_page("https://shop.example/x", None, blocked, browser, None, "X")


def test_read_page_does_not_use_browser_for_missing_pages():
    def missing(url, accept_language=None):
        raise ExtractError("the site returned HTTP 404")

    browser = FakeBrowser(page=product_page(9.5))
    with pytest.raises(ExtractError, match="404"):
        read_page("https://shop.example/x", None, missing, browser, None, "X")
    assert browser.calls == []


def test_browser_fallback_setting(tmp_path):
    path = tmp_path / "items.yaml"
    path.write_text("settings: {browser_fallback: false}\n")
    assert load_config(path).settings.browser_fallback is False
    path.write_text("settings: {browser_fallback: 'no'}\n")
    with pytest.raises(ConfigError, match="true or false"):
        load_config(path)
