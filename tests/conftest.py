"""Shared fixtures. Tests use a real PostgreSQL, because PostgreSQL enforces the main rule."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import asyncpg
import pytest

from tablecall import db
from tablecall.bookings import BookingService
from tablecall.calls import CallLog
from tablecall.restaurant import Restaurant

ROOT = Path(__file__).parents[1]
DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://tablecall:tablecall@localhost:5432/tablecall_test"
)


class FixedRestaurant(Restaurant):
    """The real config with a clock that stands still: Friday 1 January 2027, 10:00."""

    def now(self) -> datetime:
        return datetime(2027, 1, 1, 10, 0, tzinfo=self.tz)


@pytest.fixture
def restaurant() -> Restaurant:
    return FixedRestaurant.load(ROOT / "config" / "restaurant.toml")


@pytest.fixture
async def pool(restaurant):
    """An empty database for each test."""
    if not DATABASE_URL.rsplit("/", 1)[-1].endswith("_test"):
        pytest.exit("TEST_DATABASE_URL must name a database that ends in _test: it gets emptied")
    try:
        pool = await db.connect(DATABASE_URL, max_size=20)
    except (OSError, asyncpg.PostgresError) as error:
        pytest.exit(f"tests need PostgreSQL at TEST_DATABASE_URL ({error})")
    await db.prepare(pool, restaurant)
    await pool.execute("TRUNCATE bookings, staff_messages, calls, dining_tables, turns CASCADE")
    await db.prepare(pool, restaurant)
    yield pool
    await pool.close()


@pytest.fixture
def service(pool, restaurant) -> BookingService:
    return BookingService(pool, restaurant)


@pytest.fixture
def log(pool) -> CallLog:
    return CallLog(pool)


@pytest.fixture
def at(restaurant):
    """`at(2, 19, 30)` is 2 January 2027 at 19:30 in the restaurant."""

    def moment(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2027, 1, day, hour, minute, tzinfo=restaurant.tz)

    return moment
