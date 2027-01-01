"""The order rules: prices, times, and what may happen to an order. The phone agent, the register
and the kitchen board all go through this module.

The language model never works out a price or a time. It names dishes, and this code does the rest.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal, Self

import asyncpg

from .bookings import Source, new_code
from .customers import MAX_ADDRESS, MAX_NAME, MAX_NOTES, clean, normalise_phone, remember
from .menu import Line
from .restaurant import Restaurant, RuleError, either
from .speech import say_date, say_money, say_time

Kind = Literal["pickup", "delivery", "table"]
Payment = Literal["cash", "card"]
Status = Literal["new", "preparing", "ready", "on_the_way", "served", "done", "cancelled"]

# A guest's order waits as "new" until the staff accept it. The staff's own orders skip that step.
STEPS: dict[str, tuple[Status, ...]] = {
    "pickup": ("new", "preparing", "ready", "done"),
    "delivery": ("new", "preparing", "ready", "on_the_way", "done"),
    "table": ("new", "preparing", "ready", "served", "done"),
}


class OrderError(RuleError):
    """An order rule said no."""


class SoldOutError(OrderError):
    def __init__(self, names: Sequence[str], item_ids: Sequence[str]) -> None:
        super().__init__(f"We have no {either(names)} left today.")
        self.item_ids = frozenset(item_ids)


@dataclass(frozen=True, slots=True)
class Bill:
    subtotal: int
    delivery_fee: int = 0
    service_charge: int = 0

    @property
    def total(self) -> int:
        return self.subtotal + self.delivery_fee + self.service_charge


@dataclass(frozen=True, slots=True)
class Order:
    id: int
    code: str
    branch: str
    kind: str
    status: str
    table_name: str | None
    guest_name: str
    phone: str | None
    address: str
    notes: str
    subtotal: int
    delivery_fee: int
    service_charge: int
    total: int
    ready_at: datetime
    payment: str | None
    paid_at: datetime | None
    source: str
    call_id: str | None
    created_at: datetime
    lines: tuple[Line, ...]


_COLUMNS = ", ".join(name for name in Order.__dataclass_fields__ if name != "lines")
_SELECT = f"""
    SELECT {_COLUMNS}, (
        SELECT jsonb_agg(jsonb_build_object('item_id', item_id, 'name', name, 'size', size,
            'quantity', quantity, 'unit_price', unit_price, 'note', note) ORDER BY id)
        FROM order_lines WHERE order_id = orders.id
    ) AS lines
    FROM orders
"""
_OPEN = "status NOT IN ('done', 'cancelled')"


class OrderService:
    """Checks and saves orders at one branch. Finding a guest's orders covers all branches."""

    def __init__(self, pool: asyncpg.Pool, restaurant: Restaurant) -> None:
        self._pool = pool
        self.restaurant = restaurant

    def at(self, branch_id: str) -> Self:
        if branch_id == self.restaurant.branch.id:
            return self
        return type(self)(self._pool, self.restaurant.at(branch_id))

    # Checking

    def possible_times(self, kind: str) -> tuple[datetime, datetime]:
        """The first and the last time an order can be ready: today, or on the next open day."""
        restaurant, rules = self.restaurant, self.restaurant.orders
        needed = rules.delivery_minutes if kind == "delivery" else rules.pickup_minutes
        now = restaurant.now()
        for offset in range(15):
            day = restaurant.service_day(now) + timedelta(days=offset)
            opening = restaurant.opening(day)
            if opening is None:
                continue
            starts = max(now, opening[0])
            if starts <= opening[1] - timedelta(minutes=rules.last_order_minutes):
                return _round_up(starts + timedelta(minutes=needed)), opening[1]
        raise OrderError("We are closed for the next two weeks.")

    def open_now(self) -> bool:
        """Whether the kitchen takes orders at this moment."""
        now = self.restaurant.now()
        opening = self.restaurant.opening(self.restaurant.service_day(now))
        last = timedelta(minutes=self.restaurant.orders.last_order_minutes)
        return opening is not None and opening[0] <= now <= opening[1] - last

    def time_for(self, kind: str, at: time | None = None) -> datetime:
        """When the order will be ready: as soon as possible, or at the time a guest asked for."""
        first, last = self.possible_times(kind)
        if at is None:
            return first
        day = self.restaurant.service_day(first)
        wanted = self.restaurant.moment(day, at)
        if not first <= wanted <= max(first, last):
            raise OrderError(
                f"On {say_date(day)} we can have it ready from {say_time(first)} "
                f"to {say_time(last)}."
            )
        return wanted

    def bill(self, kind: str, lines: Sequence[Line]) -> Bill:
        rules, subtotal = self.restaurant.orders, sum(line.cost for line in lines)
        if kind == "delivery":
            free = 0 < rules.free_delivery_from <= subtotal
            return Bill(subtotal, delivery_fee=0 if free else rules.delivery_fee)
        if kind == "table":
            return Bill(subtotal, service_charge=round(subtotal * rules.service_percent / 100))
        return Bill(subtotal)

    def check_size(self, lines: Sequence[Line]) -> None:
        if any(line.quantity < 1 for line in lines):
            raise OrderError("Each dish needs at least one portion.")
        if sum(line.quantity for line in lines) > self.restaurant.orders.max_portions:
            raise OrderError(
                f"For more than {self.restaurant.orders.max_portions} portions, "
                "staff need to call the guest back."
            )

    def check_minimum(self, kind: str, lines: Sequence[Line]) -> None:
        least, subtotal = self.restaurant.orders.min_delivery, self.bill(kind, lines).subtotal
        if kind == "delivery" and subtotal < least:
            words = self.restaurant.currency_words
            raise OrderError(
                f"We deliver from {say_money(least, words)}, "
                f"and this order is {say_money(subtotal, words)}."
            )

    async def sold_out(self) -> set[str]:
        rows = await self._pool.fetch(
            "SELECT item_id FROM sold_out WHERE branch = $1", self.restaurant.branch.id
        )
        return {row["item_id"] for row in rows}

    async def check_in_stock(self, lines: Sequence[Line]) -> None:
        gone = await self.sold_out() & {line.item_id for line in lines}
        if gone:
            names = {line.item_id: line.name for line in lines if line.item_id in gone}
            raise SoldOutError(list(names.values()), list(names))

    # Saving

    async def place(
        self,
        *,
        kind: Kind,
        lines: Sequence[Line],
        guest_name: str,
        phone: str | None = None,
        address: str = "",
        notes: str = "",
        table_name: str | None = None,
        at: time | None = None,
        source: Source,
        call_id: str | None = None,
        instead_of: int | None = None,
    ) -> Order:
        """Save an order. `instead_of` is a guest's own order that this one replaces, while the
        kitchen has not started on it. It keeps its code.
        """
        restaurant, now = self.restaurant, self.restaurant.now()
        name = clean(guest_name, MAX_NAME)
        address = clean(address, MAX_ADDRESS) if kind == "delivery" else ""
        if not lines:
            raise OrderError("The order needs at least one dish.")
        if kind == "table" and table_name not in {t.name for t in restaurant.branch.tables}:
            raise OrderError("Choose a table of this branch.")
        if kind != "table" and not name:
            raise OrderError("The order needs a name.")
        if kind == "delivery" and not address:
            raise OrderError("A delivery needs an address.")
        self.check_size(lines)
        if source != "staff":
            self.check_minimum(kind, lines)
        await self.check_in_stock(lines)
        if source == "staff" and at is None:
            # The staff know if the kitchen is open.
            needed = restaurant.orders.delivery_minutes if kind == "delivery" else None
            minutes = needed or restaurant.orders.pickup_minutes
            ready_at = _round_up(now + timedelta(minutes=minutes))
        else:
            ready_at = self.time_for(kind, at)
        bill = self.bill(kind, lines)
        phone = normalise_phone(phone, restaurant.phone_region)
        values = {
            "branch": restaurant.branch.id,
            "kind": kind,
            "status": "preparing" if source == "staff" else "new",
            "table_name": table_name if kind == "table" else None,
            "guest_name": name,
            "phone": phone,
            "address": address,
            "notes": clean(notes, MAX_NOTES),
            "subtotal": bill.subtotal,
            "delivery_fee": bill.delivery_fee,
            "service_charge": bill.service_charge,
            "total": bill.total,
            "ready_at": ready_at,
            "source": source,
            "call_id": call_id,
            "updated_at": now,
        }
        async with self._pool.acquire() as connection, connection.transaction():
            if instead_of is None:
                values |= {"code": await new_code(connection), "created_at": now}
                places = ", ".join(f"${number}" for number in range(1, len(values) + 1))
                order_id = await connection.fetchval(
                    f"INSERT INTO orders ({', '.join(values)}) VALUES ({places}) RETURNING id",
                    *values.values(),
                )
            else:
                order_id = instead_of
                self._guest_may_change(await self._lock(connection, order_id))
                await connection.execute("DELETE FROM order_lines WHERE order_id = $1", order_id)
                changes = ", ".join(f"{name} = ${n}" for n, name in enumerate(values, 2))
                await connection.execute(
                    f"UPDATE orders SET {changes} WHERE id = $1", order_id, *values.values()
                )
            await connection.executemany(
                """
                INSERT INTO order_lines (order_id, item_id, name, size, quantity, unit_price, note)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                """,
                [
                    (order_id, x.item_id, x.name, x.size, x.quantity, x.unit_price, x.note)
                    for x in lines
                ],
            )
            if name:
                await remember(connection, phone=phone, name=name, address=address)
            return await self._read(connection, order_id)

    async def cancel(self, order_id: int, *, by_guest: bool = False) -> Order:
        async with self._pool.acquire() as connection, connection.transaction():
            order = await self._lock(connection, order_id)
            if by_guest:
                self._guest_may_change(order)
            if order["paid_at"] is not None:
                raise OrderError("That order is paid. Undo the payment first.")
            await self._set_status(connection, order_id, "cancelled")
            return await self._read(connection, order_id)

    async def move_to(self, order_id: int, status: Status) -> Order:
        """One step on or back, such as from "preparing" to "ready"."""
        async with self._pool.acquire() as connection, connection.transaction():
            order = await self._lock(connection, order_id)
            if status not in STEPS[order["kind"]]:
                raise OrderError("That step does not fit this order.")
            if status == "done" and order["paid_at"] is None:
                raise OrderError("That order is not paid yet.")
            await self._set_status(connection, order_id, status)
            return await self._read(connection, order_id)

    async def pay(self, order_ids: Sequence[int], payment: Payment) -> list[Order]:
        """Take the money, for one order or for everything at a table. An order that is already
        with the guest is then finished.
        """
        async with self._pool.acquire() as connection, connection.transaction():
            # Always in the same order, so two registers cannot wait for each other.
            for order_id in sorted(set(order_ids)):
                order = await self._lock(connection, order_id)
                if order["paid_at"] is not None:
                    raise OrderError("That order is already paid.")
                await connection.execute(
                    "UPDATE orders SET payment = $2, paid_at = $3, updated_at = $3 WHERE id = $1",
                    order_id,
                    payment,
                    self.restaurant.now(),
                )
                if order["status"] == STEPS[order["kind"]][-2]:
                    await self._set_status(connection, order_id, "done")
            return [await self._read(connection, order_id) for order_id in order_ids]

    async def undo_payment(self, order_id: int) -> Order:
        """For a wrong button. A finished order goes back to its last step."""
        async with self._pool.acquire() as connection, connection.transaction():
            order = await self._lock(connection, order_id, closed_too=True)
            if order["paid_at"] is None:
                raise OrderError("That order is not paid.")
            status = STEPS[order["kind"]][-2] if order["status"] == "done" else order["status"]
            await connection.execute(
                """
                UPDATE orders SET payment = NULL, paid_at = NULL, status = $2, updated_at = $3
                WHERE id = $1
                """,
                order_id,
                status,
                self.restaurant.now(),
            )
            return await self._read(connection, order_id)

    async def set_sold_out(self, item_id: str, sold_out: bool) -> None:
        if self.restaurant.menu.item(item_id) is None:
            raise OrderError("That dish is not on the menu.")
        query = (
            "INSERT INTO sold_out (branch, item_id) VALUES ($1, $2) ON CONFLICT DO NOTHING"
            if sold_out
            else "DELETE FROM sold_out WHERE branch = $1 AND item_id = $2"
        )
        await self._pool.execute(query, self.restaurant.branch.id, item_id)

    # Finding

    async def open_for_phone(self, phone: str) -> list[Order]:
        return await self._find(
            f"WHERE phone = $1 AND {_OPEN} ORDER BY created_at DESC LIMIT 5", phone
        )

    async def open_for_code(self, code: str) -> Order | None:
        digits = "".join(character for character in code if character.isdigit())
        found = await self._find(f"WHERE code = $1 AND {_OPEN}", digits)
        return found[0] if found else None

    async def saved_in_call(self, call_id: str) -> list[Order]:
        return await self._find("WHERE call_id = $1 AND status <> 'cancelled' ORDER BY id", call_id)

    async def of_guest(self, phone: str, limit: int = 30) -> list[Order]:
        """Every order of a guest, also old ones, for the staff."""
        return await self._find("WHERE phone = $1 ORDER BY created_at DESC LIMIT $2", phone, limit)

    async def board(self) -> list[Order]:
        """What the branch works on now, and what it finished today."""
        starts, _ = self.restaurant.service_hours(
            self.restaurant.service_day(self.restaurant.now())
        )
        return await self._find(
            f"WHERE branch = $1 AND ({_OPEN} OR updated_at >= $2) ORDER BY ready_at, id",
            self.restaurant.branch.id,
            starts,
        )

    async def sales(self, day: date) -> dict[str, Any]:
        """The money of a service day at this branch, by the time it was paid."""
        scope = (self.restaurant.branch.id, *self.restaurant.service_hours(day))
        paid = "branch = $1 AND paid_at >= $2 AND paid_at < $3"
        groups = await self._pool.fetch(
            f"""
            SELECT kind, payment, count(*) AS orders, sum(total) AS total,
                   sum(delivery_fee) AS delivery, sum(service_charge) AS service
            FROM orders WHERE {paid} GROUP BY kind, payment ORDER BY kind, payment
            """,
            *scope,
        )
        dishes = await self._pool.fetch(
            f"""
            SELECT max(l.name) AS name, sum(l.quantity) AS quantity,
                   sum(l.quantity * l.unit_price) AS total
            FROM order_lines l JOIN orders ON orders.id = l.order_id
            WHERE {paid} GROUP BY l.item_id ORDER BY quantity DESC, total DESC LIMIT 10
            """,
            *scope,
        )
        unpaid = await self._pool.fetchrow(
            f"""
            SELECT count(*) AS orders, COALESCE(sum(total), 0) AS total
            FROM orders WHERE branch = $1 AND {_OPEN} AND paid_at IS NULL
            """,
            self.restaurant.branch.id,
        )
        return {
            "day": day,
            "groups": [dict(row) for row in groups],
            "dishes": [dict(row) for row in dishes],
            "unpaid": dict(unpaid),
        }

    # Helpers

    @staticmethod
    def _guest_may_change(order: asyncpg.Record) -> None:
        if order["status"] != "new":
            raise OrderError("The kitchen has already started on that order.")

    async def _lock(
        self, connection: asyncpg.Connection, order_id: int, *, closed_too: bool = False
    ) -> asyncpg.Record:
        row = await connection.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", order_id)
        if row is None:
            raise OrderError("That order does not exist.")
        if row["status"] == "cancelled" or (row["status"] == "done" and not closed_too):
            raise OrderError(f"That order is already {row['status']}.")
        return row

    async def _set_status(
        self, connection: asyncpg.Connection, order_id: int, status: Status
    ) -> None:
        await connection.execute(
            "UPDATE orders SET status = $2, updated_at = $3 WHERE id = $1",
            order_id,
            status,
            self.restaurant.now(),
        )

    async def _read(self, connection: asyncpg.Connection, order_id: int) -> Order:
        return self._order(await connection.fetchrow(f"{_SELECT} WHERE id = $1", order_id))

    async def _find(self, rest: str, *values: object) -> list[Order]:
        return [self._order(row) for row in await self._pool.fetch(f"{_SELECT} {rest}", *values)]

    def _order(self, row: asyncpg.Record) -> Order:
        values = dict(row)
        for key in ("ready_at", "paid_at", "created_at"):
            values[key] = values[key] and values[key].astimezone(self.restaurant.tz)
        values["lines"] = tuple(Line(**line) for line in json.loads(values["lines"] or "[]"))
        return Order(**values)


def _round_up(moment: datetime) -> datetime:
    """To the next five minutes. Nobody promises dinner for 7:43."""
    spare = timedelta(
        minutes=moment.minute % 5, seconds=moment.second, microseconds=moment.microsecond
    )
    return moment + (timedelta(minutes=5) - spare if spare else spare)
