import json
from decimal import Decimal

import httpx
import pytest

from pricewatch.__main__ import check_all
from pricewatch.extract import ExtractError, Offer, extract, json_price, parse_price
from pricewatch.fetch import Fetcher, FetchError, check_url
from pricewatch.notify import Telegram
from pricewatch.rules import Plan, alerts, margin_alerts
from pricewatch.store import Store

D = Decimal
URL = "https://shop.test/p/1"


def page(price="100.00", currency="TRY", stock="InStock", name="Lamp"):
    offer = {
        "@type": "Offer", "price": price, "priceCurrency": currency,
        "availability": f"https://schema.org/{stock}",
    }
    data = {"@context": "https://schema.org", "@type": "Product", "name": name, "offers": offer}
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script></html>'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.299,90 TL", "1299.90"), ("$1,299.90", "1299.90"), ("₺1.299", "1299"),
        ("12.99", "12.99"), ("12,99", "12.99"), ("1.234.567", "1234567"),
        ("0.125", "0.125"), ("1299", "1299"), (19.9, "19.9"),
    ],
)
def test_parse_price(text, expected):
    assert parse_price(text) == D(expected)


@pytest.mark.parametrize("text", ["", "free", "0", "-5", "1.2.3,4,5"])
def test_parse_price_rejects(text):
    with pytest.raises(ExtractError):
        parse_price(text)


def test_json_price_keeps_three_decimals():
    assert json_price("1.299") == D("1.299")
    assert parse_price("1.299") == D("1299")


def test_extracts_json_ld():
    assert extract(page("1299.90")) == Offer("Lamp", D("1299.90"), "TRY", True)


def test_finds_product_inside_graph_and_skips_broken_script():
    product = {
        "@type": ["Thing", "Product"], "name": "X",
        "offers": {"@type": "AggregateOffer", "lowPrice": 5, "priceCurrency": "usd"},
    }
    html = (
        '<script type="application/ld+json">{broken</script>'
        f'<script type="application/ld+json">{json.dumps({"@graph": [product]})}</script>'
    )
    assert extract(html) == Offer("X", D(5), "USD", None)


def test_prefers_an_offer_that_is_in_stock():
    offers = [
        {"price": "80", "priceCurrency": "TRY", "availability": "OutOfStock"},
        {"price": "95", "priceCurrency": "TRY", "availability": "InStock"},
    ]
    data = json.dumps({"@type": "Product", "name": "X", "offers": offers})
    assert extract(f'<script type="application/ld+json">{data}</script>').price == D(95)


def test_falls_back_to_meta_tags():
    html = (
        '<meta property="og:title" content="Cup"><meta property="product:price:amount" '
        'content="49,90"><meta property="product:price:currency" content="TRY">'
    )
    assert extract(html) == Offer("Cup", D("49.90"), "TRY", None)


def test_page_without_price_is_an_error():
    with pytest.raises(ExtractError, match="no structured price"):
        extract("<h1>Price: 5</h1>")


def offer(price, stock=True, currency="TRY"):
    return Offer("Lamp", D(price), currency, stock)


@pytest.mark.parametrize(
    ("previous", "current", "expected"),
    [
        (None, offer(120), []),
        (None, offer(90), ["target reached"]),
        (offer(100), offer(95), ["target reached", "price fell 5.0%"]),
        (offer(94), offer(93), []),
        (offer(200), offer(150), ["price fell 25.0%"]),
        (offer(100), offer(130), []),
        (offer(120, False), offer(120), ["back in stock"]),
        (offer(120), offer(80, False), []),
        (offer(80, False), offer(80), ["target reached", "back in stock"]),
        (offer(3000), offer(100, currency="USD"), ["currency changed"]),
    ],
)
def test_alert_rules(previous, current, expected):
    found = alerts(previous, current, target=D(95), drop_percent=D(5))
    assert len(found) == len(expected)
    assert all(text.startswith(start) for text, start in zip(found, expected, strict=True))


class Outbox:
    def __init__(self):
        self.sent, self.broken = [], False

    def send(self, text):
        if self.broken:
            raise RuntimeError("down")
        self.sent.append(text)


class Site:
    """A fake shop."""

    def __init__(self):
        self.pages, self.robots, self.requests = {"/p/1": page()}, "", []

    def __call__(self, request):
        self.requests.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        body = self.pages.get(request.url.path)
        if isinstance(body, httpx.Response):
            return body
        return httpx.Response(200, text=body) if body else httpx.Response(404)


@pytest.fixture
def site():
    return Site()


def fetcher(site, addresses=("93.184.216.34",), **kwargs):
    client = httpx.Client(transport=httpx.MockTransport(site))
    defaults = {"delay": 0, "resolver": lambda host: list(addresses)}
    return Fetcher(client, **(defaults | kwargs))


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "t.db"))


def test_full_cycle_alerts_once(site, store):
    watch, outbox = store.add(URL, None, D(5)), Outbox()
    for price in ("100.00", "80.10", "80.10"):
        site.pages["/p/1"] = page(price)
        assert check_all(store, fetcher(site), outbox) == 0
    assert len(outbox.sent) == 1
    assert "price fell 19.9%" in outbox.sent[0]
    assert [o.price for _, o in store.history(watch)] == [D("100.00"), D("80.10"), D("80.10")]


def test_lost_alert_is_sent_at_the_next_check(site, store):
    store.add(URL, None, D(5))
    outbox = Outbox()
    check_all(store, fetcher(site), outbox)
    site.pages["/p/1"], outbox.broken = page("50"), True
    assert check_all(store, fetcher(site), outbox) == 1
    outbox.broken = False
    check_all(store, fetcher(site), outbox)
    assert len(outbox.sent) == 1


def test_broken_page_does_not_stop_others_and_reports_once(site, store):
    store.add("https://shop.test/missing", None, D(5))
    good, outbox = store.add(URL, None, D(5)), Outbox()
    for _ in range(5):
        assert check_all(store, fetcher(site), outbox) == 1
    assert len(store.history(good)) == 5
    assert len(outbox.sent) == 1
    assert "HTTP 404" in outbox.sent[0]


def test_adding_the_same_url_updates_it(store):
    assert store.add(URL, None, D(5)) == store.add(URL, D(10), D(7))
    assert store.watches()[0].target == D(10)


def test_robots_rules_are_respected(site):
    site.robots = "User-agent: *\nDisallow: /p/"
    with pytest.raises(FetchError, match="robots"):
        fetcher(site).get(URL)
    assert site.requests == ["/robots.txt"]


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fd00::1"])
def test_private_addresses_are_blocked(site, address):
    with pytest.raises(FetchError, match="public"):
        fetcher(site, addresses=("93.184.216.34", address)).get(URL)
    assert site.requests == []


def test_redirect_to_private_address_is_blocked(site):
    site.pages["/p/1"] = httpx.Response(302, headers={"location": "http://internal.test/"})
    addresses = {"shop.test": ["93.184.216.34"], "internal.test": ["10.0.0.1"]}
    with pytest.raises(FetchError, match="internal.test"):
        fetcher(site, resolver=addresses.__getitem__).get(URL)


def test_only_http_urls():
    with pytest.raises(FetchError):
        check_url("file:///etc/passwd")


def test_waits_between_requests_to_one_host(site):
    waits = []
    f = fetcher(site, delay=5, sleep=waits.append, clock=lambda: 100.0)
    f.get(URL)
    f.get(URL)
    assert waits == [5.0]


def test_telegram_error_does_not_leak_the_token():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(RuntimeError) as caught:
        Telegram("SECRET", "1", client).send("hi")
    assert "SECRET" not in str(caught.value)


PLAN = Plan(cost=D(60), fee_percent=D(20), min_margin=D(15))


def test_margin_after_fees():
    assert PLAN.margin(D(100)) == D(20)
    assert PLAN.margin(D(60)) == D(-20)


@pytest.mark.parametrize(
    ("previous", "current", "expected"),
    [
        (None, 100, []),
        (None, 90, ["margin is only 13.3%"]),
        (100, 90, ["margin fell to 13.3% (limit 15%)"]),
        (90, 89, []),
        (90, 100, ["margin recovered to 20.0% (limit 15%)"]),
        (100, 110, []),
    ],
)
def test_margin_alerts(previous, current, expected):
    before = offer(previous) if previous else None
    assert margin_alerts(before, offer(current), PLAN) == expected


def test_margin_alert_in_the_full_cycle(site, store):
    store.add(URL, None, D(50), PLAN)
    outbox = Outbox()
    for price in ("100", "88", "87"):
        site.pages["/p/1"] = page(price)
        check_all(store, fetcher(site), outbox)
    assert len(outbox.sent) == 1
    assert "margin fell to" in outbox.sent[0]
