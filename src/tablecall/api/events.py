"""Live updates for the staff page, from PostgreSQL's LISTEN and NOTIFY."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import asyncpg

logger = logging.getLogger(__name__)

_KEEP_ALIVE = 20.0


class ChangeFeed:
    """One database connection listens, and every open staff page gets a copy."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._listeners: set[asyncio.Queue[str]] = set()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _listen(self) -> None:
        while True:
            try:
                connection = await asyncpg.connect(self._database_url)
                try:
                    await connection.add_listener("tablecall", self._publish)
                    # Pages may have missed something while the connection was down.
                    self._publish(None, 0, "", "bookings")
                    while not connection.is_closed():
                        await asyncio.sleep(5)
                        await connection.execute("SELECT 1")
                finally:
                    await connection.close(timeout=2)
            except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
                logger.warning("lost the database connection for live updates, retrying")
                await asyncio.sleep(3)

    def _publish(self, _connection: object, _pid: int, _channel: str, payload: object) -> None:
        for queue in self._listeners:
            # A page that is too slow loses nothing: the updates it has already say "reload".
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(str(payload))

    async def stream(self) -> AsyncIterator[str]:
        """Server-sent events. Each one names the kind of thing that changed."""
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=20)
        self._listeners.add(queue)
        try:
            yield ": connected\n\n"
            while True:
                try:
                    changed = await asyncio.wait_for(queue.get(), _KEEP_ALIVE)
                    yield f"data: {changed}\n\n"
                except TimeoutError:
                    yield ": still here\n\n"
        finally:
            self._listeners.discard(queue)
