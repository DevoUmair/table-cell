"""Connecting to PostgreSQL and preparing its tables."""

from __future__ import annotations

from importlib.resources import files

import asyncpg

from .restaurant import Restaurant

# Any fixed number works. It stops the API and the agent from preparing the tables together.
_SETUP_LOCK = 7_265_001


async def connect(database_url: str, *, max_size: int = 5) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        database_url, min_size=1, max_size=max_size, command_timeout=10, timeout=10
    )


async def prepare(pool: asyncpg.Pool, restaurant: Restaurant) -> None:
    """Create what is missing and copy the restaurant's tables from the config file."""
    schema = files("tablecall").joinpath("schema.sql").read_text(encoding="utf-8")
    async with pool.acquire() as connection, connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock($1)", _SETUP_LOCK)
        await connection.execute(schema)
        tables = [
            (table.name, table.seats, table.area, branch.id)
            for branch in restaurant.branches
            for table in branch.tables
        ]
        await connection.executemany(
            """
            INSERT INTO dining_tables (name, seats, area, branch) VALUES ($1, $2, $3, $4)
            ON CONFLICT (name) DO UPDATE SET seats = EXCLUDED.seats, area = EXCLUDED.area,
                branch = EXCLUDED.branch, active = true
            """,
            tables,
        )
        await connection.execute(
            "UPDATE dining_tables SET active = false WHERE name <> ALL($1::text[])",
            [name for name, *_ in tables],
        )
        # Bookings from before there were branches.
        await connection.execute(
            """
            UPDATE bookings SET branch = t.branch FROM dining_tables t
            WHERE t.name = bookings.table_name AND bookings.branch = '' AND t.branch <> ''
            """
        )
