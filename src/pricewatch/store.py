"""SQLite history. Prices are stored as text because floats cannot hold 0.10 exactly."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal

from .extract import Offer
from .rules import Plan

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    target TEXT,
    drop_percent TEXT NOT NULL,
    cost TEXT,
    fee_percent TEXT,
    min_margin TEXT,
    failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS prices (
    id INTEGER PRIMARY KEY,
    watch_id INTEGER NOT NULL REFERENCES watches(id) ON DELETE CASCADE,
    seen_at REAL NOT NULL,
    title TEXT NOT NULL,
    price TEXT NOT NULL,
    currency TEXT NOT NULL,
    in_stock INTEGER
);
CREATE INDEX IF NOT EXISTS prices_watch ON prices (watch_id, id);
"""


@dataclass(frozen=True)
class Watch:
    id: int
    url: str
    target: Decimal | None
    drop_percent: Decimal
    plan: Plan | None
    failures: int
    last_error: str | None


def _plan(row: sqlite3.Row) -> Plan | None:
    if row["cost"] is None:
        return None
    return Plan(*(Decimal(row[name]) for name in ("cost", "fee_percent", "min_margin")))


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(
        self, url: str, target: Decimal | None, drop_percent: Decimal, plan: Plan | None = None
    ) -> int:
        numbers = (None, None, None)
        if plan:
            numbers = (str(plan.cost), str(plan.fee_percent), str(plan.min_margin))
        with self._db() as db:
            row = db.execute(
                "INSERT INTO watches (url, target, drop_percent, cost, fee_percent, min_margin) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (url) DO UPDATE SET target = excluded.target, "
                "drop_percent = excluded.drop_percent, cost = excluded.cost, "
                "fee_percent = excluded.fee_percent, min_margin = excluded.min_margin "
                "RETURNING id",
                (url, str(target) if target is not None else None, str(drop_percent), *numbers),
            ).fetchone()
            return row["id"]

    def watches(self) -> list[Watch]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM watches ORDER BY id").fetchall()
        return [
            Watch(
                r["id"], r["url"], Decimal(r["target"]) if r["target"] else None,
                Decimal(r["drop_percent"]), _plan(r), r["failures"], r["last_error"],
            )
            for r in rows
        ]

    def history(self, watch_id: int) -> list[tuple[float, Offer]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM prices WHERE watch_id = ? ORDER BY id", (watch_id,)
            ).fetchall()
        return [
            (
                r["seen_at"],
                Offer(
                    r["title"], Decimal(r["price"]), r["currency"],
                    None if r["in_stock"] is None else bool(r["in_stock"]),
                ),
            )
            for r in rows
        ]

    def record(self, watch_id: int, offer: Offer, now: float) -> None:
        with self._db() as db:
            stock = None if offer.in_stock is None else int(offer.in_stock)
            db.execute(
                "INSERT INTO prices (watch_id, seen_at, title, price, currency, in_stock) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (watch_id, now, offer.title, str(offer.price), offer.currency, stock),
            )
            db.execute(
                "UPDATE watches SET failures = 0, last_error = NULL WHERE id = ?", (watch_id,)
            )

    def fail(self, watch_id: int, error: str) -> int:
        with self._db() as db:
            row = db.execute(
                "UPDATE watches SET failures = failures + 1, last_error = ? WHERE id = ? "
                "RETURNING failures",
                (error, watch_id),
            ).fetchone()
            return row["failures"]
