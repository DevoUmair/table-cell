"""The booking rules. The phone agent and the staff page both go through this module.

A language model never decides whether a table is free. It calls these functions, and
PostgreSQL has the last word.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Self

import asyncpg

from .customers import MAX_NAME, MAX_NOTES, clean, normalise_phone, remember
from .restaurant import Restaurant, RuleError
from .speech import say_date, say_time

Source = Literal["phone", "browser", "staff"]


class BookingError(RuleError):
    """A booking rule said no."""


class NoTableError(BookingError):
    """No table is free at that time. ``alternatives`` holds the nearest times that are."""

    def __init__(self, message: str, alternatives: list[datetime]) -> None:
        super().__init__(message)
        self.alternatives = alternatives


@dataclass(frozen=True, slots=True)
class Booking:
    id: int
    code: str
    branch: str
    table_name: str
    guest_name: str
    phone: str | None
    party_size: int
    starts_at: datetime
    ends_at: datetime
    status: str
    notes: str
    source: str
    call_id: str | None


_COLUMNS = ", ".join(Booking.__dataclass_fields__)


class BookingService:
    """Checks and saves bookings at one branch. Finding a guest's bookings covers all branches."""

    def __init__(self, pool: asyncpg.Pool, restaurant: Restaurant) -> None:
        self._pool = pool
        self.restaurant = restaurant

    def at(self, branch_id: str) -> Self:
        if branch_id == self.restaurant.branch.id:
            return self
        return type(self)(self._pool, self.restaurant.at(branch_id))

    # Checking

    def check_party(self, party_size: int) -> None:
        if party_size < 1:
            raise BookingError("The party needs at least one person.")
        if party_size > self.restaurant.largest_table:
            raise BookingError(
                f"Our largest table seats {self.restaurant.largest_table}. "
                "For a bigger group, staff need to call the guest back."
            )

    def check_day(self, day: date) -> None:
        """The rules for a date, when the time is not known yet."""
        now, rules = self.restaurant.now(), self.restaurant.booking
        if day < self.restaurant.service_day(now):
            raise BookingError("That date has already passed.")
        if day > now.date() + timedelta(days=rules.max_days_ahead):
            raise BookingError(f"We take bookings up to {rules.max_days_ahead} days ahead.")
        if not self.restaurant.slots(day):
            raise BookingError(f"We are closed on {say_date(day)}.")

    def check_rules(self, starts_at: datetime, party_size: int) -> None:
        """Every rule that does not depend on other bookings."""
        restaurant, rules = self.restaurant, self.restaurant.booking
        if starts_at.tzinfo is None:
            raise ValueError("starts_at needs a time zone")
        self.check_party(party_size)
        now = restaurant.now()
        if starts_at < now:
            raise BookingError("That time has already passed.")
        if starts_at < now + timedelta(minutes=rules.min_notice_minutes):
            raise BookingError(f"We need at least {rules.min_notice_minutes} minutes' notice.")
        day = restaurant.service_day(starts_at)
        self.check_day(day)
        slots = restaurant.slots(day)
        if not slots[0] <= starts_at <= slots[-1]:
            raise BookingError(
                f"On {say_date(day)} the first booking is at {say_time(slots[0])} "
                f"and the last is at {say_time(slots[-1])}."
            )
        if starts_at not in slots:
            raise BookingError(f"Bookings start every {rules.slot_minutes} minutes.")

    async def free_slots(
        self, day: date, party_size: int, *, ignore_booking: int | None = None
    ) -> list[datetime]:
        """Start times on a day with at least one table that is free and big enough."""
        earliest = self.restaurant.now() + timedelta(
            minutes=self.restaurant.booking.min_notice_minutes
        )
        slots = [slot for slot in self.restaurant.slots(day) if slot >= earliest]
        if not slots:
            return []
        rows = await self._pool.fetch(
            """
            SELECT slot FROM unnest($1::timestamptz[]) AS slot
            WHERE EXISTS (
                SELECT 1 FROM dining_tables t
                WHERE t.active AND t.branch = $5 AND t.seats >= $2 AND NOT EXISTS (
                    SELECT 1 FROM bookings b
                    WHERE b.table_name = t.name AND b.status = 'confirmed'
                      AND b.id IS DISTINCT FROM $4
                      AND tstzrange(b.starts_at, b.ends_at) && tstzrange(slot, slot + $3)
                )
            )
            ORDER BY slot
            """,
            slots,
            party_size,
            self.restaurant.booking.duration,
            ignore_booking,
            self.restaurant.branch.id,
        )
        return [row["slot"].astimezone(self.restaurant.tz) for row in rows]

    async def check_available(
        self, starts_at: datetime, party_size: int, *, ignore_booking: int | None = None
    ) -> None:
        """Raise when the time cannot be booked. Does not hold the table."""
        self.check_rules(starts_at, party_size)
        day = self.restaurant.service_day(starts_at)
        free = await self.free_slots(day, party_size, ignore_booking=ignore_booking)
        if starts_at not in free:
            raise self.no_table(starts_at, free)

    @staticmethod
    def no_table(starts_at: datetime, free: list[datetime]) -> NoTableError:
        nearest = sorted(sorted(free, key=lambda slot: abs(slot - starts_at))[:3])
        return NoTableError("No table is free at that time.", nearest)

    # Saving

    async def create(
        self,
        *,
        guest_name: str,
        phone: str | None,
        party_size: int,
        starts_at: datetime,
        notes: str = "",
        source: Source,
        call_id: str | None = None,
    ) -> Booking:
        self.check_rules(starts_at, party_size)
        name = clean(guest_name, MAX_NAME)
        if not name:
            raise BookingError("The booking needs a name.")
        phone = normalise_phone(phone, self.restaurant.phone_region)
        async with self._pool.acquire() as connection, connection.transaction():
            for table in await self._fitting_tables(connection, party_size):
                try:
                    # A nested transaction, so a clash undoes this one attempt only.
                    async with connection.transaction():
                        row = await connection.fetchrow(
                            f"""
                            INSERT INTO bookings (code, table_name, guest_name, phone, party_size,
                                starts_at, ends_at, notes, source, call_id, branch)
                            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                            RETURNING {_COLUMNS}
                            """,
                            await new_code(connection),
                            table,
                            name,
                            phone,
                            party_size,
                            starts_at,
                            self._ends_at(starts_at),
                            clean(notes, MAX_NOTES),
                            source,
                            call_id,
                            self.restaurant.branch.id,
                        )
                    await remember(connection, phone=phone, name=name)
                    return self._booking(row)
                except asyncpg.ExclusionViolationError:
                    continue
        free = await self.free_slots(self.restaurant.service_day(starts_at), party_size)
        raise self.no_table(starts_at, free)

    async def change(self, booking_id: int, *, starts_at: datetime, party_size: int) -> Booking:
        """Move a booking to another time at the same branch. The guest keeps the old one if the
        new time is not free.
        """
        branch = await self._pool.fetchval("SELECT branch FROM bookings WHERE id = $1", booking_id)
        if branch is None:
            raise BookingError("That booking does not exist.")
        if branch != self.restaurant.branch.id:
            return await self.at(branch).change(
                booking_id, starts_at=starts_at, party_size=party_size
            )
        self.check_rules(starts_at, party_size)
        async with self._pool.acquire() as connection, connection.transaction():
            current = await self._lock_upcoming(connection, booking_id)
            tables = await self._fitting_tables(connection, party_size)
            # Stay at the same table when it still fits.
            tables.sort(key=lambda table: table != current["table_name"])
            for table in tables:
                try:
                    async with connection.transaction():
                        row = await connection.fetchrow(
                            f"""
                            UPDATE bookings SET table_name = $2, party_size = $3, starts_at = $4,
                                ends_at = $5, updated_at = now()
                            WHERE id = $1 RETURNING {_COLUMNS}
                            """,
                            booking_id,
                            table,
                            party_size,
                            starts_at,
                            self._ends_at(starts_at),
                        )
                    return self._booking(row)
                except asyncpg.ExclusionViolationError:
                    continue
        free = await self.free_slots(
            self.restaurant.service_day(starts_at), party_size, ignore_booking=booking_id
        )
        raise self.no_table(starts_at, free)

    async def cancel(self, booking_id: int) -> Booking:
        async with self._pool.acquire() as connection, connection.transaction():
            await self._lock_upcoming(connection, booking_id)
            row = await connection.fetchrow(
                f"""
                UPDATE bookings SET status = 'cancelled', updated_at = now()
                WHERE id = $1 RETURNING {_COLUMNS}
                """,
                booking_id,
            )
        return self._booking(row)

    # Finding

    async def upcoming_for_phone(self, phone: str) -> list[Booking]:
        rows = await self._pool.fetch(
            f"""
            SELECT {_COLUMNS} FROM bookings
            WHERE phone = $1 AND status = 'confirmed' AND starts_at > $2
            ORDER BY starts_at LIMIT 5
            """,
            phone,
            self.restaurant.now(),
        )
        return [self._booking(row) for row in rows]

    async def saved_in_call(self, call_id: str, starts_at: datetime) -> list[Booking]:
        rows = await self._pool.fetch(
            f"""
            SELECT {_COLUMNS} FROM bookings
            WHERE call_id = $1 AND starts_at = $2 AND status = 'confirmed' ORDER BY id
            """,
            call_id,
            starts_at,
        )
        return [self._booking(row) for row in rows]

    async def upcoming_for_code(self, code: str) -> Booking | None:
        digits = "".join(character for character in code if character.isdigit())
        row = await self._pool.fetchrow(
            f"""
            SELECT {_COLUMNS} FROM bookings
            WHERE code = $1 AND status = 'confirmed' AND starts_at > $2
            """,
            digits,
            self.restaurant.now(),
        )
        return self._booking(row) if row else None

    async def of_guest(self, phone: str, limit: int = 30) -> list[Booking]:
        """Every booking of a guest, also old ones, for the staff."""
        rows = await self._pool.fetch(
            f"SELECT {_COLUMNS} FROM bookings WHERE phone = $1 ORDER BY starts_at DESC LIMIT $2",
            phone,
            limit,
        )
        return [self._booking(row) for row in rows]

    async def on_day(self, day: date) -> list[Booking]:
        """Every booking of a service day at this branch, cancelled ones included."""
        opening = self.restaurant.opening(day)
        if opening is None:
            midnight = datetime.combine(day, datetime.min.time(), self.restaurant.tz)
            opening = (midnight, midnight + timedelta(days=1))
        rows = await self._pool.fetch(
            f"""
            SELECT {_COLUMNS} FROM bookings
            WHERE starts_at >= $1 AND starts_at < $2 AND branch = $3
            ORDER BY starts_at, table_name
            """,
            *opening,
            self.restaurant.branch.id,
        )
        return [self._booking(row) for row in rows]

    def overlaps(self, booking: Booking, starts_at: datetime) -> bool:
        """Whether a table taken at that time would overlap with the booking."""
        return booking.starts_at < self._ends_at(starts_at) and starts_at < booking.ends_at

    # Helpers

    def _ends_at(self, starts_at: datetime) -> datetime:
        return starts_at.astimezone(UTC) + self.restaurant.booking.duration

    def _booking(self, row: asyncpg.Record) -> Booking:
        values = dict(row)
        for key in ("starts_at", "ends_at"):
            values[key] = values[key].astimezone(self.restaurant.tz)
        return Booking(**values)

    async def _fitting_tables(self, connection: asyncpg.Connection, party_size: int) -> list[str]:
        """Smallest first, so two guests do not take the table for eight.

        The rows stay locked until the transaction ends. Without that, two calls saving at the
        same moment could each wait for the other's booking, which PostgreSQL ends as a deadlock.
        """
        rows = await connection.fetch(
            """
            SELECT name FROM dining_tables WHERE active AND seats >= $1 AND branch = $2
            ORDER BY seats, name FOR NO KEY UPDATE
            """,
            party_size,
            self.restaurant.branch.id,
        )
        return [row["name"] for row in rows]

    async def _lock_upcoming(
        self, connection: asyncpg.Connection, booking_id: int
    ) -> asyncpg.Record:
        row = await connection.fetchrow(
            "SELECT * FROM bookings WHERE id = $1 FOR UPDATE", booking_id
        )
        if row is None:
            raise BookingError("That booking does not exist.")
        if row["status"] != "confirmed":
            raise BookingError("That booking is already cancelled.")
        if row["starts_at"] <= self.restaurant.now():
            raise BookingError("That booking has already started.")
        return row


async def new_code(connection: asyncpg.Connection) -> str:
    """Six digits, because digits are the easiest thing to say on a phone. No open order and no
    booking has the same one, so a guest never has to say which of the two a code is for.
    """
    for _ in range(20):
        code = f"{secrets.randbelow(900_000) + 100_000}"
        taken = await connection.fetchval(
            """
            SELECT EXISTS (SELECT 1 FROM bookings WHERE code = $1 AND status = 'confirmed')
                OR EXISTS (SELECT 1 FROM orders
                    WHERE code = $1 AND status NOT IN ('done', 'cancelled'))
            """,
            code,
        )
        if not taken:
            return code
    raise RuntimeError("could not find a free code")
