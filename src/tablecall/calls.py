"""Records of calls and messages, and the limits that protect the free phone minutes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import asyncpg

Channel = Literal["phone", "browser"]
Outcome = Literal[
    "booked",
    "changed",
    "cancelled",
    "ordered",
    "order_changed",
    "order_cancelled",
    "message",
    "transferred",
    "no_action",
    "refused",
    "failed",
]


@dataclass(frozen=True, slots=True)
class Call:
    id: str
    caller_phone: str | None
    channel: str
    started_at: datetime
    ended_at: datetime | None
    outcome: str
    median_delay: float | None
    # The models that answered. Empty while the call lasts, and when nobody said anything.
    stt_model: str | None
    llm_models: list[str] | None
    tts_model: str | None


@dataclass(frozen=True, slots=True)
class StaffMessage:
    id: int
    guest_name: str
    phone: str | None
    body: str
    created_at: datetime
    done_at: datetime | None


_MESSAGE_COLUMNS = ", ".join(StaffMessage.__dataclass_fields__)


class CallLog:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def start(self, call_id: str, *, caller_phone: str | None, channel: Channel) -> None:
        await self._pool.execute(
            """
            INSERT INTO calls (id, caller_phone, channel) VALUES ($1, $2, $3)
            ON CONFLICT (id) DO NOTHING
            """,
            call_id,
            caller_phone,
            channel,
        )

    async def finish(
        self,
        call_id: str,
        *,
        outcome: Outcome,
        median_delay: float | None = None,
        transcript: list[dict[str, Any]] | None = None,
    ) -> None:
        await self._pool.execute(
            """
            UPDATE calls SET ended_at = now(), outcome = $2, median_delay = $3, transcript = $4
            WHERE id = $1
            """,
            call_id,
            outcome,
            median_delay,
            json.dumps(transcript) if transcript is not None else None,
        )

    async def over_limit(
        self, caller_phone: str | None, *, channel: Channel, per_caller: int, in_total: int
    ) -> bool:
        """Whether the calls of the last 24 hours, this one included, pass a limit."""
        row = await self._pool.fetchrow(
            """
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE caller_phone = $1) AS same_caller
            FROM calls
            WHERE started_at > now() - interval '24 hours' AND channel = $2
            """,
            caller_phone,
            channel,
        )
        return row["total"] > in_total or row["same_caller"] > per_caller

    async def recent(self, limit: int = 30) -> list[Call]:
        rows = await self._pool.fetch(
            """
            SELECT id, caller_phone, channel, started_at, ended_at, outcome, median_delay,
                   stt_model, llm_models, tts_model
            FROM (SELECT * FROM calls ORDER BY started_at DESC LIMIT $1) AS call
            CROSS JOIN LATERAL (
                SELECT max(stt_model) AS stt_model, max(tts_model) AS tts_model,
                       array_agg(DISTINCT llm_model) FILTER (WHERE llm_model <> '') AS llm_models
                FROM turns WHERE call_id = call.id
            ) AS used
            ORDER BY started_at DESC
            """,
            limit,
        )
        return [Call(**row) for row in rows]

    async def leave_message(
        self, *, call_id: str | None, guest_name: str, phone: str | None, body: str
    ) -> None:
        await self._pool.execute(
            """
            INSERT INTO staff_messages (call_id, guest_name, phone, body)
            VALUES ($1, $2, $3, $4)
            """,
            call_id,
            guest_name.strip()[:80] or "Unknown",
            phone,
            body.strip()[:500],
        )

    async def messages(self, limit: int = 30) -> list[StaffMessage]:
        rows = await self._pool.fetch(
            f"""
            SELECT {_MESSAGE_COLUMNS} FROM staff_messages
            ORDER BY done_at IS NOT NULL, created_at DESC LIMIT $1
            """,
            limit,
        )
        return [StaffMessage(**row) for row in rows]

    async def mark_done(self, message_id: int) -> bool:
        result = await self._pool.execute(
            "UPDATE staff_messages SET done_at = now() WHERE id = $1 AND done_at IS NULL",
            message_id,
        )
        return result == "UPDATE 1"
