"""Who the guests are. A guest is known by their phone number, from bookings and from orders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg
import phonenumbers

MAX_NAME = 80
MAX_NOTES = 300
MAX_ADDRESS = 200


@dataclass(frozen=True, slots=True)
class Customer:
    id: int
    phone: str
    name: str
    address: str
    notes: str
    first_seen: datetime
    last_seen: datetime


_COLUMNS = ", ".join(Customer.__dataclass_fields__)


def normalise_phone(raw: str | None, region: str) -> str | None:
    """A phone number as +94771234567, or None when it is not a possible number."""
    if not raw:
        return None
    try:
        number = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_possible_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def clean(text: str, limit: int) -> str:
    """One line, no control characters, not too long."""
    printable = "".join(character if character.isprintable() else " " for character in text)
    return " ".join(printable.split())[:limit]


async def remember(
    connection: asyncpg.Connection, *, phone: str | None, name: str, address: str = ""
) -> None:
    """Note a guest who books or orders. Call this in the same transaction.

    The first name stays, because anyone can say a number that is not theirs. The staff can
    change it. The address is the last one that an order went to.
    """
    if phone is None:
        return
    await connection.execute(
        """
        INSERT INTO customers (phone, name, address) VALUES ($1, $2, $3)
        ON CONFLICT (phone) DO UPDATE SET last_seen = now(),
            address = COALESCE(NULLIF(EXCLUDED.address, ''), customers.address)
        """,
        phone,
        name,
        address,
    )


class CustomerBook:
    def __init__(self, pool: asyncpg.Pool, region: str) -> None:
        self._pool = pool
        self._region = region

    async def search(self, words: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """Guests with this name or number, the latest first. Empty words find everyone."""
        digits = "".join(character for character in words if character.isdigit())
        phone = normalise_phone(words, self._region) if len(digits) > 6 else None
        rows = await self._pool.fetch(
            f"""
            SELECT {_COLUMNS},
                (SELECT count(*) FROM bookings b
                    WHERE b.phone = c.phone AND b.status = 'confirmed') AS bookings,
                (SELECT count(*) FROM orders o
                    WHERE o.phone = c.phone AND o.status <> 'cancelled') AS orders,
                (SELECT COALESCE(sum(total), 0) FROM orders o
                    WHERE o.phone = c.phone AND o.paid_at IS NOT NULL) AS spent
            FROM customers c
            WHERE $1 = '' OR strpos(lower(name), lower($1)) > 0
                OR ($2 <> '' AND strpos(phone, $2) > 0) OR phone = $3
            ORDER BY last_seen DESC LIMIT $4
            """,
            words.strip(),
            digits.lstrip("0"),
            phone,
            limit,
        )
        return [dict(row) for row in rows]

    async def get(self, customer_id: int) -> Customer | None:
        row = await self._pool.fetchrow(
            f"SELECT {_COLUMNS} FROM customers WHERE id = $1", customer_id
        )
        return Customer(**row) if row else None

    async def change(
        self, customer_id: int, *, name: str, address: str, notes: str
    ) -> Customer | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE customers SET name = $2, address = $3, notes = $4 WHERE id = $1
            RETURNING {_COLUMNS}
            """,
            customer_id,
            clean(name, MAX_NAME),
            clean(address, MAX_ADDRESS),
            clean(notes, MAX_NOTES),
        )
        return Customer(**row) if row else None
