"""Shared fixtures. Tests use a real PostgreSQL, because PostgreSQL enforces the main rule."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import asyncpg
import pytest
from livekit.agents import AgentSession

from tablecall import db
from tablecall.agent.restaurant_agent import RestaurantAgent
from tablecall.agent.state import CallState
from tablecall.bookings import BookingService
from tablecall.calls import CallLog
from tablecall.orders import OrderService
from tablecall.restaurant import Restaurant

from .conversation import CALLER, Conversation
from .scripted_llm import ScriptedLLM

ROOT = Path(__file__).parents[1]
DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://tablecall:tablecall@localhost:5432/tablecall_test"
)


class FixedRestaurant(Restaurant):
    """The real config with a clock that stands still: Friday 1 January 2027, 10:00."""

    def now(self) -> datetime:
        return datetime(2027, 1, 1, 10, 0, tzinfo=self.tz)


@pytest.fixture
def branches() -> Restaurant:
    """The restaurant with all its branches. Kandy is the first one."""
    return FixedRestaurant.load(ROOT / "config" / "restaurant.toml")


@pytest.fixture
def restaurant(branches) -> Restaurant:
    """Only the branch in Kandy. Most rules have nothing to do with the number of branches."""
    return branches.model_copy(update={"branches": branches.branches[:1]})


@pytest.fixture
async def pool(branches):
    """An empty database for each test."""
    if not DATABASE_URL.rsplit("/", 1)[-1].endswith("_test"):
        pytest.exit("TEST_DATABASE_URL must name a database that ends in _test: it gets emptied")
    try:
        pool = await db.connect(DATABASE_URL, max_size=20)
    except (OSError, asyncpg.PostgresError) as error:
        pytest.exit(f"tests need PostgreSQL at TEST_DATABASE_URL ({error})")
    await db.prepare(pool, branches)
    await pool.execute(
        "TRUNCATE bookings, orders, customers, sold_out, staff_messages, calls, dining_tables, "
        "turns CASCADE"
    )
    await db.prepare(pool, branches)
    yield pool
    await pool.close()


@pytest.fixture
def service(pool, restaurant) -> BookingService:
    return BookingService(pool, restaurant)


@pytest.fixture
def orders(pool, restaurant) -> OrderService:
    return OrderService(pool, restaurant)


@pytest.fixture
def log(pool) -> CallLog:
    return CallLog(pool)


@pytest.fixture
async def call(pool, service, orders, log):
    """Starts a call. `await call(None)` is a caller who hides their number."""
    sessions: list[AgentSession] = []

    async def start(
        caller_phone: str | None = CALLER, channel="phone", at: Restaurant | None = None
    ) -> Conversation:
        state = CallState(
            call_id=f"call-{len(sessions)}",
            channel=channel,
            caller_phone=caller_phone,
            bookings=BookingService(pool, at) if at else service,
            orders=OrderService(pool, at) if at else orders,
            log=log,
        )
        await log.start(state.call_id, caller_phone=caller_phone, channel=channel)
        await state.recognise_caller()
        model = ScriptedLLM()
        session = AgentSession(llm=model, userdata=state)
        sessions.append(session)
        await session.start(RestaurantAgent(state))
        return Conversation(session, model, state)

    yield start
    for session in sessions:
        await session.aclose()


@pytest.fixture
def at(restaurant):
    """`at(2, 19, 30)` is 2 January 2027 at 19:30 in the restaurant."""

    def moment(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2027, 1, day, hour, minute, tzinfo=restaurant.tz)

    return moment
