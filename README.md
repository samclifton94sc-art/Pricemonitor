# Pricemonitor

Watches the prices of things you buy regularly and sends a notification to your
phone when one is a good deal. It runs on GitHub Actions twice a day, for free,
with nothing to keep switched on.

You get a notification when an item's price:

- is at or below a **target** price you set, or
- is **15% or more below its usual price** (the median over the last 90 days), or
- is the **lowest in 90 days** (at least 2% under the previous low).

The last two rules need 7 days of price history first, so they start working
about a week after you add an item. Each deal is announced once. You only hear
about it again if the price drops further, or after the deal ends and a new one
starts. If a link stops working for 3 checks in a row, you get one warning.

## Set up (about 5 minutes)

1. **Install ntfy on your phone** ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) /
   [iPhone](https://apps.apple.com/app/ntfy/id1625396347)). Subscribe to a new topic
   with a long, unguessable name, such as `prices-k3v9x2m7q4`. Anyone who knows
   the name can read your alerts, so treat it like a password.
2. **Store the topic as a secret.** In this repo, open **Settings → Secrets and
   variables → Actions → New repository secret**. Name it `NTFY_TOPIC` and paste
   your topic name as the value.
3. **Add your items** to [`items.yaml`](items.yaml). Click the file on GitHub, then
   the pencil icon, and commit. Saving the file runs a check straight away.
4. **Watch it run** on the **Actions** tab. After the first run,
   [`data/summary.md`](data/summary.md) shows every item's current price.

## Adding items

```yaml
items:
  - name: Coffee beans 1kg
    url: https://www.example-shop.com/products/coffee-beans-1kg
    target: 12.00              # optional

  - name: Toothbrush heads 8-pack
    urls:                      # the same product at several shops; you're told the cheapest
      - https://www.shop-one.example/toothbrush-heads-8
      - https://www.shop-two.example/p/12345
    drop_percent: 20           # optional: this item only
```

Use the link to the product page itself, for the exact size or variant you buy.

Prices are read from the data that shops embed in their pages for Google
(schema.org product data, or product meta tags), so most online shops work
with no extra setup. If a shop's price isn't found, the summary says so. Add a
CSS `selector` pointing at the price on the page:

```yaml
  - name: Running socks
    url: https://www.small-shop.example/socks
    selector: ".product-price .amount"
```

To find one, right-click the price in Chrome, choose **Inspect**, and use the
highlighted element's class.

## Running it on your own computer (optional)

```bash
pip install -r requirements.txt
```

```bash
python -m pricewatch try https://www.example-shop.com/products/coffee-beans-1kg
```

```bash
NTFY_TOPIC=your-topic python -m pricewatch test-notify
```

`try` shows the price found on a page, which is handy before adding a link.
Add `--browser` to load the page straight in Chrome.
`check --dry-run` runs a full check without saving or notifying. Run the tests
with `pip install pytest` then `pytest`.

## Limits

- **Bot protection.** Some big retailers (Amazon, many supermarkets) block
  automated visits. When a page is blocked, or shows no price, the check
  retries it once in Google Chrome. That gets past bot checks that look for
  scripts, but not shops that refuse GitHub's servers outright; those show
  "blocked even in a real browser" in the summary. Getting around a shop's
  block may go against its terms of use. To turn the Chrome retry off, set
  `browser_fallback: false` under `settings` in `items.yaml`.
- **Prices loaded by JavaScript.** The Chrome retry also covers pages whose
  price only appears after their scripts run. Use `selector` if the price still
  isn't found.
- **Run time.** Each page retried in Chrome adds up to about 30 seconds to a check.
- **This repo is public.** Your item list and price history are visible to
  anyone. Your ntfy topic is not, because it lives in a secret. To keep the
  list private, switch the repo to private under Settings → General. Private
  repos get 2,000 free Actions minutes a month; this uses about 60.
- GitHub turns off scheduled workflows in a public repo after 60 days without
  activity. The price history commits after each check should keep it active.
  If checks ever stop, re-enable the workflow on the Actions tab.

## Files

| Path | What it is |
|---|---|
| `items.yaml` | Your item list and alert settings |
| `data/summary.md` | Latest prices, usual prices, lows and deals |
| `data/history.csv` | Every price ever recorded |
| `data/state.json` | Which deals you've been told about, and failing links |
| `.github/workflows/check-prices.yml` | The schedule (07:17 and 19:17 UTC) |
| `pricewatch/` | The code |
