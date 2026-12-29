"""Alert rules. Pure functions of the previous and the current offer."""

from decimal import Decimal

from .extract import Offer


def alerts(
    previous: Offer | None, current: Offer, target: Decimal | None, drop_percent: Decimal
) -> list[str]:
    """Compare two checks. Each alert fires on the change, not on every later check."""
    found = []
    price = f"{current.price} {current.currency}".strip()
    if previous and previous.currency != current.currency:
        # 100 USD to 3000 TRY is not a price rise. Start again from here.
        old, new = previous.currency or "unknown", current.currency or "unknown"
        found.append(f"currency changed from {old} to {new}")
        previous = None

    available = current.in_stock is not False
    if target is not None and available and current.price <= target:
        was_met = previous and previous.in_stock is not False and previous.price <= target
        if not was_met:
            found.append(f"target reached: {price}")
    if previous and available and current.price < previous.price:
        change = (previous.price - current.price) / previous.price * 100
        if change >= drop_percent:
            found.append(f"price fell {change:.1f}%: {previous.price} to {price}")
    if previous and previous.in_stock is False and current.in_stock is True:
        found.append(f"back in stock: {price}")
    return found
