"""How long each part of an answer took. Kept for real calls and for benchmark runs alike.

It holds times and model names only, never what was said.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import astuple, dataclass, fields
from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg

Source = Literal["call", "benchmark"]


@dataclass
class Turn:
    """One answer of the agent. All times are in seconds. None: it was not measured."""

    source: Source
    call_id: str | None
    stt_model: str
    llm_model: str
    tts_model: str
    at: datetime

    # From the guest's last word until ...
    words_after: float | None = None  # ... the words are written down
    turn_after: float | None = None  # ... the agent decides that the guest has finished
    answer_after: float | None = None  # ... the first sound of the answer: the whole way

    # Speech recognition, only for a model that reads a finished piece of sound.
    stt_time: float | None = None
    stt_sound: float | None = None
    # Wrong words as a share of the words that were said. Known only in a benchmark run.
    word_errors: float | None = None

    # The language model. With several requests for one answer: the first token of the first one,
    # and everything else added up.
    ttft: float | None = None
    llm_time: float | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None

    # The voice: from the text to the first sound (TTFA), to the last sound, and its length.
    ttfa: float | None = None
    tts_time: float | None = None
    tts_sound: float | None = None


_COLUMNS = [field.name for field in fields(Turn)]


class TurnLog:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def save(self, turns: Sequence[Turn]) -> None:
        if turns:
            await self._pool.copy_records_to_table(
                "turns", records=[astuple(turn) for turn in turns], columns=_COLUMNS
            )

    async def recent(self, *, days: int | None, limit: int = 2000) -> list[dict[str, Any]]:
        """The newest answers first."""
        rows = await self._pool.fetch(
            f"""
            SELECT id, {", ".join(_COLUMNS)} FROM turns
            WHERE $1::int IS NULL OR at > now() - make_interval(days => $1)
            ORDER BY at DESC, id DESC LIMIT $2
            """,
            days,
            limit,
        )
        return [dict(row) for row in rows]


def now() -> datetime:
    return datetime.now(UTC)
