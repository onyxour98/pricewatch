"""Read a price from the structured data that shops publish for search engines."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser


class ExtractError(Exception):
    pass


@dataclass(frozen=True)
class Offer:
    title: str
    price: Decimal
    currency: str
    in_stock: bool | None


def parse_price(value: object) -> Decimal:
    """Accepts ``1299.9``, ``1.299,90``, ``1,299.90``, ``₺1.299`` and similar."""
    text = re.sub(r"[^\d.,-]", "", str(value))
    last_dot, last_comma = text.rfind("."), text.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        # Both appear: the last one is the decimal separator.
        thousands = "," if last_dot > last_comma else "."
        text = text.replace(thousands, "").replace(",", ".")
    elif last_comma >= 0 or last_dot >= 0:
        mark = "," if last_comma >= 0 else "."
        head, _, tail = text.rpartition(mark)
        # "1.299" is a thousand; "12.99" and "0.125" are decimals.
        grouped = text.count(mark) > 1 or (len(tail) == 3 and head.lstrip("-") not in ("", "0"))
        text = text.replace(mark, "") if grouped else text.replace(mark, ".")
    try:
        price = Decimal(text)
    except InvalidOperation:
        raise ExtractError(f"cannot read a price from {str(value)[:40]!r}") from None
    if price <= 0:
        raise ExtractError(f"price must be positive, got {price}")
    return price


def json_price(value: object) -> Decimal:
    """In JSON-LD a dot is always the decimal separator, so ``1.299`` is not 1299."""
    if isinstance(value, bool) or value is None:
        raise ExtractError("no price")
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        price = Decimal(text)
        if price > 0:
            return price
    return parse_price(text)


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.meta: dict[str, str] = {}
        self._capture = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._capture = True
            self.scripts.append("")
        elif tag == "meta":
            name = values.get("property") or values.get("name")
            if name:
                self.meta.setdefault(name.lower(), values.get("content", ""))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._capture = False

    def handle_data(self, data: str) -> None:
        if self._capture:
            self.scripts[-1] += data


def _walk(node: object) -> Iterator[dict]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _is_type(node: dict, *names: str) -> bool:
    kinds = node.get("@type", [])
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return any(str(kind).rsplit("/", 1)[-1] in names for kind in kinds)


def _stock(value: object) -> bool | None:
    name = str(value or "").rsplit("/", 1)[-1].lower().replace(" ", "").replace("_", "")
    if name in ("instock", "limitedavailability", "onlineonly", "instoreonly"):
        return True
    if name in ("outofstock", "soldout", "discontinued"):
        return False
    return None


def _from_json_ld(scripts: list[str]) -> Offer | None:
    for script in scripts:
        try:
            data = json.loads(script, strict=False)
        except json.JSONDecodeError:
            continue
        for product in (n for n in _walk(data) if _is_type(n, "Product", "ProductGroup")):
            found = []
            for offer in _walk(product.get("offers", [])):
                price = offer.get("price", offer.get("lowPrice"))
                try:
                    amount = json_price(price)
                except ExtractError:
                    continue
                currency = str(offer.get("priceCurrency") or "").upper()
                found.append((amount, currency, _stock(offer.get("availability"))))
            if found:
                # Prefer something that can be bought, then the cheapest.
                amount, currency, stock = min(found, key=lambda o: (o[2] is False, o[0]))
                return Offer(str(product.get("name") or ""), amount, currency, stock)
    return None


def _from_meta(meta: dict[str, str]) -> Offer | None:
    for prefix in ("product:price:", "og:price:"):
        amount = meta.get(prefix + "amount")
        if amount:
            stock = _stock(meta.get("product:availability") or meta.get("og:availability"))
            currency = meta.get(prefix + "currency", "").upper()
            return Offer(meta.get("og:title", ""), parse_price(amount), currency, stock)
    return None


def extract(html: str) -> Offer:
    page = _Page()
    page.feed(html)
    offer = _from_json_ld(page.scripts) or _from_meta(page.meta)
    if offer is None:
        raise ExtractError("the page has no structured price data")
    return offer
