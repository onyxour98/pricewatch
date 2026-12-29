# pricewatch

Tracks product prices and sends an alert when something worth knowing changes. It reads the
structured data that shops publish for search engines, so there are no CSS selectors to
repair after every redesign.

## Why this exists

I sell on Trendyol and Amazon. The question there is rarely "is it cheaper today?" but "if
this is the market price now, do I still earn anything after commission?" So pricewatch can
watch a product from the seller's side too:

```bash
pricewatch add "https://shop.example/product/1" --cost 60 --fee 20 --min-margin 15
```

At a price of 100 the margin is 20%. When the market falls to 90 it is 13.3%, and you get one
message. You get another when it recovers. Fees differ by category, so use your own numbers.

```mermaid
flowchart LR
    C[cron] --> F[Fetch: robots.txt, pause, public hosts only]
    F --> E[Extract: JSON-LD, then meta tags]
    E --> R[Compare with last price]
    R -->|change| N[Telegram or console]
    N -->|sent| H[(SQLite history)]
    R -->|no change| H
```

## Use it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pricewatch add "https://shop.example/product/1" --target 900 --drop 5
pricewatch check
pricewatch history 1
```

Run `pricewatch check` from cron. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to receive
alerts in Telegram; otherwise they are printed.

| Alert | When |
| --- | --- |
| Target reached | The price moves to or below `--target`, or returns to stock there |
| Price fell | It drops by at least `--drop` percent since the last check |
| Back in stock | It was sold out and can be bought again |
| Margin crossed the limit | Only with `--cost`: after the fee, it moved below or back above `--min-margin` |
| Currency changed | Prices are no longer comparable |
| Watch is failing | Three failed checks in a row, reported once |

## Design decisions

**Decimal, never float.** Prices are stored as text and compared as `Decimal`.

**One string, two meanings.** `1.299` is a thousand on a Turkish page but 1.299 in JSON-LD,
where the dot is always decimal. The two cases have separate parsers.

**Save after sending.** The new price is stored only when the alert went out. If Telegram is
down, the next check sees the same change and tries again. The cost is that a crash between
the two steps can send an alert twice.

**Silence is suspicious.** A page that stops working looks the same as a price that stops
changing, so repeated failures raise their own alert.

**URLs are untrusted.** Every hop of a redirect must resolve to a public address, and
downloads stop at 3 MB.

## Limits

- `--cost` must be in the currency of the page; there is no exchange rate conversion.
- Pages without structured price data, or that build it with JavaScript, are not supported.
- It does not try to get around bot protection. Check a shop's terms before tracking it.
- The address check and the connection resolve the name separately, so a hostile DNS server
  could still answer differently the second time. Block private ranges at the firewall if
  other people can add URLs.
- A slow fall of 1% per check never reaches a 5% limit. Use `--target` for that.

## Tests

`pytest` runs the full cycle against a fake shop: extraction, rules, lost alerts, robots.txt
and redirects. It has not been tested against a list of real shops.

## Credits

Inspired by [changedetection.io](https://github.com/dgtlmoon/changedetection.io), a far more
complete tool. No code was copied. Built with the help of Claude Code.
