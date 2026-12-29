import argparse
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from .extract import ExtractError, extract
from .fetch import Fetcher, FetchError, check_url
from .notify import Notifier, from_environment
from .rules import Plan, alerts, margin_alerts
from .store import Store

FAILURES_BEFORE_ALERT = 3


def check_all(
    store: Store, fetcher: Fetcher, notifier: Notifier, clock: Callable[[], float] = time.time
) -> int:
    """Check every watch once. One broken page never stops the others."""
    problems = 0
    for watch in store.watches():
        try:
            offer = extract(fetcher.get(watch.url))
        except (FetchError, ExtractError) as exc:
            problems += 1
            # Silence looks like "no change", so a watch that keeps failing must speak up once.
            if store.fail(watch.id, str(exc)) == FAILURES_BEFORE_ALERT:
                text = f"failed {FAILURES_BEFORE_ALERT} times in a row: {exc}"
                _notify(notifier, watch.url, [text], watch.url)
            continue
        history = store.history(watch.id)
        previous = history[-1][1] if history else None
        messages = alerts(previous, offer, watch.target, watch.drop_percent)
        if watch.plan:
            messages += margin_alerts(previous, offer, watch.plan)
        if _notify(notifier, offer.title or watch.url, messages, watch.url):
            store.record(watch.id, offer, clock())
        else:
            # The price is not saved, so the next check finds the same change again.
            problems += 1
    return problems


def _notify(notifier: Notifier, title: str, messages: list[str], url: str) -> bool:
    if not messages:
        return True
    try:
        notifier.send("\n".join([title, *messages, url]))
    except RuntimeError as exc:
        print(f"alert not sent: {exc}", file=sys.stderr)
        return False
    return True


def positive(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = Decimal(0)
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("must be a positive number")
    return value


def percent(text: str) -> Decimal:
    value = Decimal(0) if text.strip() == "0" else positive(text)
    if value >= 100:
        raise argparse.ArgumentTypeError("must be below 100")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(prog="pricewatch")
    parser.add_argument("--db", default="pricewatch.db")
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="watch a product page")
    adding.add_argument("url")
    adding.add_argument("--target", type=positive, help="alert at or below this price")
    adding.add_argument("--drop", type=positive, default=Decimal(5), help="alert on a fall of N%%")
    adding.add_argument("--cost", type=positive, help="your cost per unit, in the page currency")
    adding.add_argument("--fee", type=percent, default=Decimal(0), help="marketplace fee in %%")
    adding.add_argument("--min-margin", type=percent, default=Decimal(15), help="in %%")
    commands.add_parser("list", help="show all watches")
    commands.add_parser("check", help="check every watch once; run it from cron")
    showing = commands.add_parser("history", help="show the prices of one watch")
    showing.add_argument("id", type=int)
    args = parser.parse_args()
    store = Store(args.db)

    if args.command == "add":
        try:
            check_url(args.url)
        except FetchError as exc:
            parser.error(str(exc))
        plan = Plan(args.cost, args.fee, args.min_margin) if args.cost else None
        print(f"watch {store.add(args.url, args.target, args.drop, plan)} saved")
    elif args.command == "list":
        for watch in store.watches():
            history = store.history(watch.id)
            offer = history[-1][1] if history else None
            last = f"{offer.price} {offer.currency}" if offer else "no price yet"
            if offer and watch.plan:
                last += f"  margin {watch.plan.margin(offer.price):.1f}%"
            error = f"  ({watch.failures} failures: {watch.last_error})" if watch.failures else ""
            print(f"{watch.id}  {last}  {watch.url}{error}")
    elif args.command == "history":
        for seen_at, offer in store.history(args.id):
            when = datetime.fromtimestamp(seen_at, UTC).strftime("%Y-%m-%d %H:%M")
            stock = {True: "in stock", False: "out of stock", None: ""}[offer.in_stock]
            print(f"{when}  {offer.price} {offer.currency}  {stock}".rstrip())
    else:
        return int(check_all(store, Fetcher(), from_environment()) > 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
