"""Alert rules. Pure functions of the previous and the current offer."""

from dataclasses import dataclass
from decimal import Decimal

from .extract import Offer


@dataclass(frozen=True)
class Plan:
    """What a reseller needs to know: is selling at this price still worth it?"""

    cost: Decimal  # buying and shipping one unit, in the currency of the page
    fee_percent: Decimal  # commission of the marketplace
    min_margin: Decimal  # percent of the selling price

    def margin(self, price: Decimal) -> Decimal:
        return (price * (1 - self.fee_percent / 100) - self.cost) / price * 100


def margin_alerts(previous: Offer | None, current: Offer, plan: Plan) -> list[str]:
    """Fires when the margin crosses the limit, in either direction."""
    now = plan.margin(current.price)
    if previous and previous.currency == current.currency:
        before = plan.margin(previous.price)
    else:
        before = None
    good = now >= plan.min_margin
    if before is None:
        # A product that starts below the limit is news, one that starts above is not.
        return [] if good else [f"margin is only {now:.1f}%"]
    if good == (before >= plan.min_margin):
        return []
    word = "recovered to" if good else "fell to"
    return [f"margin {word} {now:.1f}% (limit {plan.min_margin}%)"]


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
