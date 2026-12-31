"""Runs the recorded guest against each combination of models, and keeps the times."""

from __future__ import annotations

import argparse
import asyncio
import itertools
import logging
from statistics import median

import aiohttp
from livekit.agents import llm
from livekit.plugins import silero
from pydantic import ValidationError

from .. import db
from ..agent.state import CallState
from ..agent.worker import build_llm, build_session, chat_model, load_hearing
from ..measure import Turn, TurnLog
from ..restaurant import Restaurant
from ..settings import Settings, get_settings
from .fake_call import NoAnswer, NoMessages, OnlyLooking, play
from .score import SENTENCES


async def run(arguments: argparse.Namespace) -> bool:
    # A model that is out of quota shows up in the results, so its whole story is not needed.
    for name in ("livekit", "asyncio"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    base = get_settings()
    restaurant = Restaurant.load(base.restaurant_file)
    setups = list(
        itertools.product(
            arguments.stt or [base.stt_model],
            arguments.llm or [None],
            arguments.tts or [base.tts_model],
        )
    ) * max(1, arguments.repeat)
    try:
        # Read again from .env with these two changed, so a wrong name is refused at once.
        for stt_model, _, tts_model in setups:
            Settings(stt_model=stt_model, tts_model=tts_model)
    except ValidationError as error:
        print(f"FAIL  {error.errors()[0]['msg']}")
        return False
    print(f"{len(setups)} runs, about {len(setups)} to {2 * len(setups)} minutes.\n", flush=True)

    all_good = True
    vad = silero.VAD.load()
    pool = await db.connect(base.database_url, max_size=2)
    try:
        await db.prepare(pool, restaurant)
        async with aiohttp.ClientSession() as http:
            for stt_model, which, tts_model in setups:
                settings = Settings(stt_model=stt_model, tts_model=tts_model)
                name = f"{stt_model} + {_llm_name(settings, which)} + {tts_model}"
                state = CallState(
                    "benchmark", "browser", None, OnlyLooking(pool, restaurant), NoMessages(pool)
                )
                try:
                    await asyncio.to_thread(load_hearing, settings)
                    model = _llm(settings, which)
                    session = build_session(settings, state, vad, model=model, http=http)
                    turns = await play(
                        session,
                        state,
                        stt_model=stt_model,
                        tts_model=tts_model,
                        sentences=SENTENCES,
                        pause=arguments.pause,
                    )
                except NoAnswer as problem:
                    all_good = False
                    await TurnLog(pool).save(problem.turns)
                    kept = f"\n      {len(problem.turns)} answers before it are kept."
                    print(f"FAIL  {name}: {problem}{kept if problem.turns else ''}", flush=True)
                    continue
                except (MemoryError, OSError, RuntimeError, ValueError) as problem:
                    # Loading failed: too little memory, no download, or no such model.
                    all_good = False
                    reason = str(problem).splitlines()[0][:200] if str(problem) else ""
                    print(f"FAIL  {name}: {type(problem).__name__} {reason}", flush=True)
                    continue
                await TurnLog(pool).save(turns)
                print(f"OK    {name}\n      {_summary(turns)}", flush=True)
    finally:
        await pool.close()
    print("\nSee the page /benchmark for the full report.")
    return all_good


def _llm(settings: Settings, which: str | None) -> llm.LLM:
    if which is None:
        return build_llm(settings)
    if which == "main":
        return chat_model(
            settings.llm_base_url,
            settings.llm_model,
            settings.llm_api_key,
            settings.llm_reasoning_effort,
        )
    if not (settings.llm_fallback_base_url and settings.llm_fallback_model):
        raise NoAnswer("there is no second model in .env")
    return chat_model(
        settings.llm_fallback_base_url,
        settings.llm_fallback_model,
        settings.llm_fallback_api_key,
        settings.llm_fallback_reasoning_effort,
    )


def _llm_name(settings: Settings, which: str | None) -> str:
    return (settings.llm_fallback_model if which == "fallback" else settings.llm_model) or "none"


def _summary(turns: list[Turn]) -> str:
    def middle(name: str) -> str:
        values = [getattr(turn, name) for turn in turns if getattr(turn, name) is not None]
        return f"{median(values):.2f} s" if values else "-"

    errors = [turn.word_errors for turn in turns if turn.word_errors is not None]
    wrong = f"{sum(errors) / len(errors):.0%}" if errors else "-"
    return (
        f"answer after {middle('answer_after')}, TTFT {middle('ttft')}, TTFA {middle('ttfa')}, "
        f"wrong words {wrong}"
    )
