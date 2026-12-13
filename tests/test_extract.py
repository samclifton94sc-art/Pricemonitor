import json

import pytest

from pricewatch.extract import ExtractError, currency_from_text, extract_price, parse_price


def page(head="", body=""):
    return f"<html><head><title>Shop page</title>{head}</head><body>{body}</body></html>"


def jsonld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


@pytest.mark.parametrize(
    "text, expected",
    [
        ("£19.99", 19.99),
        ("$1,234.56", 1234.56),
        ("1.234,56 €", 1234.56),
        ("1 234,56 €", 1234.56),
        ("12,5", 12.5),
        ("€0,99", 0.99),
        ("1,234", 1234.0),
        ("1.234", 1234.0),
        ("CHF 1'299.00", 1299.0),
        ("From £5", 5.0),
        ("Now £7.00 ", 7.0),
        ("no price here", None),
        (None, None),
    ],
)
def test_parse_price(text, expected):
    assert parse_price(text) == expected


def test_currency_from_text():
    assert currency_from_text("£4.99") == "GBP"
    assert currency_from_text("4,99 €") == "EUR"
    assert currency_from_text("CAD 10") == "CAD"
    assert currency_from_text("10") is None


def test_jsonld_simple_offer():
    html = page(jsonld({
        "@context": "https://schema.org", "@type": "Product", "name": "Coffee beans 1kg",
        "offers": {"@type": "Offer", "price": "13.40", "priceCurrency": "GBP",
                   "availability": "https://schema.org/InStock"},
    }))
    r = extract_price(html)
    assert (r.price, r.currency, r.in_stock, r.title, r.source) == (13.4, "GBP", True, "Coffee beans 1kg", "json-ld")


def test_jsonld_graph_prefers_in_stock_offer_and_reads_was_price():
    html = page(jsonld({
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebPage", "name": "Page"},
            {"@type": ["Product"], "name": "Socks", "offers": [
                {"@type": "Offer", "price": 5.0, "priceCurrency": "USD",
                 "availability": "http://schema.org/OutOfStock"},
                {"@type": "Offer", "price": 8.0, "priceCurrency": "USD", "availability": "InStock",
                 "priceSpecification": [
                     {"@type": "UnitPriceSpecification", "price": 8.0, "priceCurrency": "USD"},
                     {"@type": "UnitPriceSpecification", "price": 12.0,
                      "priceType": "https://schema.org/StrikethroughPrice"},
                 ]},
            ]},
        ],
    }))
    r = extract_price(html)
    assert (r.price, r.in_stock, r.was_price) == (8.0, True, 12.0)


def test_jsonld_all_out_of_stock_still_reports_price():
    html = page(jsonld({"@type": "Product", "offers": {"price": "9.99", "availability": "SoldOut"}}))
    r = extract_price(html)
    assert (r.price, r.in_stock) == (9.99, False)


def test_jsonld_aggregate_offer_and_schema_url_type():
    html = page(jsonld({"@type": "http://schema.org/Product", "name": "Kettle",
                        "offers": {"@type": "AggregateOffer", "lowPrice": "24.5", "highPrice": "30",
                                   "priceCurrency": "EUR"}}))
    assert extract_price(html).price == 24.5


def test_jsonld_price_only_in_price_specification():
    html = page(jsonld({"@type": "Product", "offers": {
        "@type": "Offer", "priceSpecification": {"price": "3.25", "priceCurrency": "GBP"}}}))
    r = extract_price(html)
    assert (r.price, r.currency) == (3.25, "GBP")


def test_skips_non_product_jsonld_and_broken_json_then_uses_meta():
    head = (
        '<script type="application/ld+json">{not json</script>'
        + jsonld({"@type": "BreadcrumbList", "itemListElement": []})
        + '<meta property="og:title" content="Tea bags">'
        + '<meta property="product:price:amount" content="4.50">'
        + '<meta property="product:price:currency" content="GBP">'
        + '<meta property="product:availability" content="in stock">'
    )
    r = extract_price(page(head))
    assert (r.price, r.currency, r.in_stock, r.title, r.source) == (4.5, "GBP", True, "Tea bags", "meta")


def test_meta_sale_price_wins():
    head = ('<meta property="product:price:amount" content="10">'
            '<meta property="product:sale_price:amount" content="7.5">')
    assert extract_price(page(head)).price == 7.5


def test_microdata():
    body = ('<div itemscope itemtype="https://schema.org/Product"><span itemprop="name">Pan</span>'
            '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
            '<meta itemprop="priceCurrency" content="EUR"><span itemprop="price" content="19.90">19,90 €</span>'
            '<link itemprop="availability" href="https://schema.org/OutOfStock"></div></div>')
    r = extract_price(page(body=body))
    assert (r.price, r.currency, r.in_stock, r.source) == (19.9, "EUR", False, "microdata")


def test_selector_overrides_metadata():
    html = page('<meta property="product:price:amount" content="99">',
                '<div class="price"><span class="now">£1,049.00</span></div>')
    r = extract_price(html, selector=".price .now")
    assert (r.price, r.currency, r.source) == (1049.0, "GBP", "selector")


def test_selector_problems_are_explained():
    with pytest.raises(ExtractError, match="matched nothing"):
        extract_price(page(body="<p>hi</p>"), selector=".price")
    with pytest.raises(ExtractError, match="isn't a price"):
        extract_price(page(body='<p class="price">Call us</p>'), selector=".price")


def test_no_price_and_bot_check_pages():
    with pytest.raises(ExtractError, match="add a `selector`"):
        extract_price(page(body="<h1>Product</h1>"))
    with pytest.raises(ExtractError, match="bot-check"):
        extract_price(page(body="<div id='px-captcha'></div>Please verify you are a human"))


def test_zero_price_is_ignored():
    html = page(jsonld({"@type": "Product", "offers": {"price": "0"}}))
    with pytest.raises(ExtractError):
        extract_price(html)
