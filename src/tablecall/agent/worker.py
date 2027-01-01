"""Answers calls: joins the room, sets up the voice, and cleans up when the call ends."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Coroutine
from statistics import median
from typing import Any

import aiohttp
from livekit import rtc
from livekit.agents import (
    AgentServer,
    AgentSession,
    AgentStateChangedEvent,
    APIStatusError,
    ErrorEvent,
    FunctionToolsExecutedEvent,
    JobContext,
    JobProcess,
    UserStateChangedEvent,
    llm,
    stt,
    tts,
)
from livekit.agents.vad import VAD
from livekit.agents.voice.room_io import RoomOptions
from livekit.plugins import openai, silero, tinyasr
from pydantic import SecretStr

from .. import db
from ..bookings import BookingService
from ..calls import CallLog, Channel
from ..customers import normalise_phone
from ..measure import TurnLog
from ..orders import OrderService
from ..restaurant import Restaurant
from ..settings import GROQ, GROQ_URL, Settings, get_settings
from . import whisper
from .chat_model import ChatModel
from .pocket_tts import PocketTTS
from .restaurant_agent import RestaurantAgent
from .state import CallState
from .stopwatch import Stopwatch

logger = logging.getLogger("tablecall.agent")

LANGUAGE = "en"
settings = get_settings()

HangUp = Callable[[str], Coroutine[Any, Any, None]]


def load_models(process: JobProcess) -> None:
    """Runs before a call arrives, so that no caller waits for a model to load."""
    load_hearing(settings)
    process.userdata["vad"] = silero.VAD.load()


def load_hearing(settings: Settings) -> None:
    if settings.stt_model == "tinyasr":
        tinyasr.load(LANGUAGE)
    elif not settings.stt_model.startswith(GROQ):
        whisper.load(settings.stt_model.removeprefix("whisper-"))


def share_in_use(worker: AgentServer) -> float:
    """1.0 when every place is taken. LiveKit then stops sending calls to this server."""
    return len(worker.active_jobs) / settings.max_calls_at_once


server = AgentServer(
    ws_url=settings.livekit_url,
    api_key=settings.livekit_api_key,
    api_secret=settings.livekit_api_secret.get_secret_value(),
    setup_fnc=load_models,
    # The first start downloads the speech model, which takes longer than the default 10 seconds.
    initialize_process_timeout=120,
    num_idle_processes=1,
    load_fnc=share_in_use,
    load_threshold=0.99,
)


async def prepare_database() -> None:
    """Runs once when the worker starts, not on every call."""
    pool = await db.connect(settings.database_url, max_size=1)
    try:
        await db.prepare(pool, Restaurant.load(settings.restaurant_file))
    finally:
        await pool.close()


def build_llm(settings: Settings) -> llm.LLM:
    models: list[llm.LLM] = [
        chat_model(one.base_url, one.name, one.key, one.effort)
        for one in settings.language_models()
    ]
    return models[0] if len(models) == 1 else llm.FallbackAdapter(models, attempt_timeout=6)


class ShortLimits(logging.Filter):
    """A used-up limit is normal on a free plan. It gets one line in the log, not a page."""

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        if isinstance(error, APIStatusError) and error.status_code == 429:
            record.msg = f"{record.msg}: the limit of {getattr(record, 'llm', 'it')} is used up"
            record.exc_info = None
        return True


logging.getLogger("livekit.agents").addFilter(ShortLimits())


def chat_model(base_url: str, model: str, key: SecretStr, effort: str | None) -> ChatModel:
    # A strict schema demands every detail in every call. Models leave out what the caller has not
    # said, as they are told to, and Groq then refuses the whole answer.
    options: dict[str, Any] = {"_strict_tool_schema": False}
    if effort and "openrouter.ai" in base_url:
        # OpenRouter has its own words for this, the same ones for every model behind it.
        options["extra_body"] = {"reasoning": {"effort": effort}}
    elif effort:
        options["reasoning_effort"] = effort
    # Google ignores a temperature now, and says that later models will refuse it.
    if "generativelanguage.googleapis.com" not in base_url:
        options |= {"temperature": 0.2, "parallel_tool_calls": False}
    return ChatModel(
        base_url=base_url, model=model, api_key=key.get_secret_value() or "not-needed", **options
    )


def build_stt(settings: Settings, restaurant: Restaurant) -> stt.STT:
    name = settings.stt_model
    if name == "tinyasr":
        return tinyasr.STT(language=LANGUAGE, keyterms=restaurant.names_to_hear)
    if name.startswith(GROQ):
        return openai.STT(
            model=name.removeprefix(GROQ),
            language=LANGUAGE,
            base_url=GROQ_URL,
            api_key=settings.groq_key() or "missing",
        )
    return whisper.WhisperSTT(
        name.removeprefix("whisper-"), language=LANGUAGE, keyterms=restaurant.names_to_hear
    )


def build_tts(settings: Settings, http: aiohttp.ClientSession | None = None) -> tts.TTS:
    """The voice. Outside a call there is no shared `http` session, so it has to be given."""
    if settings.tts_model == "kokoro":
        return openai.TTS(
            model="kokoro",
            voice=settings.kokoro_voice,
            base_url=settings.kokoro_url,
            api_key="not-needed",
            response_format="pcm",
        )
    return PocketTTS(
        base_url=settings.pocket_tts_url, voice=settings.pocket_tts_voice, http_session=http
    )


def build_session(
    settings: Settings,
    state: CallState,
    vad: VAD,
    *,
    model: llm.LLM | None = None,
    http: aiohttp.ClientSession | None = None,
) -> AgentSession[CallState]:
    """Everything that hears, thinks and speaks. A benchmark run uses it too, so it measures the
    same thing that a guest gets."""
    return AgentSession(
        userdata=state,
        stt=build_stt(settings, state.bookings.restaurant),
        llm=model or build_llm(settings),
        tts=build_tts(settings, http),
        vad=vad,
        turn_handling={
            # Both decisions are made on this machine, so no audio leaves it for them.
            # TinyASR can also end a turn itself, but it waits 3 seconds after a short answer that
            # sounds unfinished. A fixed pause is steadier: 0.55 s of silence, then this delay.
            "turn_detection": "vad",
            "endpointing": {"min_delay": 0.6},
            "interruption": {"mode": "vad"},
            # Guessing the answer early is faster, but it uses up a free model quota.
            "preemptive_generation": {"enabled": False},
        },
        max_tool_steps=4,
        user_away_timeout=12.0,
    )


@server.rtc_session(agent_name=settings.agent_name)
async def answer(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}
    restaurant = Restaurant.load(settings.restaurant_file)
    pool = await db.connect(settings.database_url, max_size=2)
    log = CallLog(pool)
    await ctx.connect()
    caller = await ctx.wait_for_participant()

    on_phone = caller.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
    channel: Channel = "phone" if on_phone else "browser"
    caller_phone = normalise_phone(
        caller.attributes.get("sip.phoneNumber"), restaurant.phone_region
    )

    async def transfer() -> None:
        await ctx.transfer_sip_participant(caller, f"tel:{settings.staff_phone}")

    state = CallState(
        call_id=ctx.job.id,
        channel=channel,
        caller_phone=caller_phone,
        bookings=BookingService(pool, restaurant),
        orders=OrderService(pool, restaurant),
        log=log,
        transfer=transfer if on_phone and settings.staff_phone else None,
    )
    await log.start(state.call_id, caller_phone=caller_phone, channel=channel)

    session = build_session(settings, state, ctx.proc.userdata["vad"])
    stopwatch = Stopwatch(
        session,
        source="call",
        stt_model=settings.stt_model,
        tts_model=settings.tts_model,
        call_id=state.call_id,
    )

    async def clean_up() -> None:
        delays = [turn.answer_after for turn in stopwatch.turns if turn.answer_after]
        try:
            # First, because the staff page reads both as soon as the call is marked as over.
            await TurnLog(pool).save(stopwatch.turns)
        finally:
            await log.finish(
                state.call_id,
                outcome=state.outcome,
                median_delay=median(delays) if delays else None,
                transcript=_transcript(session) if settings.store_transcripts else None,
            )
            await pool.close()

    ctx.add_shutdown_callback(clean_up)

    async def hang_up(words: str) -> None:
        await session.say(words, allow_interruptions=False)
        await ctx.delete_room()
        ctx.shutdown(reason="agent hung up")

    _watch_errors(session, state, hang_up)
    _watch_silence(session, hang_up)

    if await log.over_limit(
        caller_phone,
        channel=channel,
        per_caller=settings.max_calls_per_caller_per_day,
        in_total=settings.max_calls_per_day if on_phone else settings.max_browser_calls_per_day,
    ):
        state.outcome = "refused"
        logger.warning("call refused: daily limit reached")
        await ctx.delete_room()
        ctx.shutdown(reason="daily limit")
        return

    await state.recognise_caller()
    await _show_models(ctx.room, session, stopwatch)
    _show_page(ctx.room, session, state)
    await session.start(
        agent=RestaurantAgent(state),
        room=ctx.room,
        room_options=RoomOptions(participant_identity=caller.identity),
        record=False,
    )

    async def stop_long_call() -> None:
        await asyncio.sleep(settings.max_call_minutes * 60)
        await hang_up(
            "I am sorry, but this call has reached its time limit. Please call again. Goodbye."
        )

    timer = asyncio.create_task(stop_long_call())
    session.once("close", lambda _event: timer.cancel())


async def _show_models(
    room: rtc.Room, session: AgentSession[CallState], stopwatch: Stopwatch
) -> None:
    """Tell the call page which models it is talking to. The second language model may take over."""
    shown = settings.llm_model
    tasks: set[asyncio.Task[None]] = set()
    await room.local_participant.set_attributes(
        {"stt": settings.stt_model, "llm": shown, "tts": settings.tts_model}
    )

    @session.on("agent_state_changed")
    def on_state(event: AgentStateChangedEvent) -> None:
        nonlocal shown
        used = stopwatch.turns[-1].llm_model if stopwatch.turns else ""
        if event.new_state == "listening" and used and used != shown:
            shown = used
            task = asyncio.create_task(room.local_participant.set_attributes({"llm": used}))
            tasks.add(task)
            task.add_done_callback(tasks.discard)


def _show_page(room: rtc.Room, session: AgentSession[CallState], state: CallState) -> None:
    """Keep the call page up to date: the branch, the ticket, and what the agent wants to show. Only
    this caller is in the room."""
    shown: dict[str, str] = {}
    tasks: set[asyncio.Task[None]] = set()

    def update(_event: FunctionToolsExecutedEvent | None = None) -> None:
        now = {name: json.dumps(value) for name, value in state.for_page().items()}
        changed = {name: value for name, value in now.items() if shown.get(name) != value}
        if not changed:
            return
        shown.update(changed)
        task = asyncio.create_task(room.local_participant.set_attributes(changed))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    update()
    session.on("function_tools_executed", update)


def _watch_errors(session: AgentSession[CallState], state: CallState, hang_up: HangUp) -> None:
    """When no language model answers, ask the caller to say it again: most limits are for one
    minute. The second time in a row, say what is wrong and hang up. Never leave them in silence."""
    tasks: set[asyncio.Task[None]] = set()
    failed_at: int | None = None

    @session.on("error")
    def on_error(event: ErrorEvent) -> None:
        nonlocal failed_at
        if getattr(event.error, "recoverable", True) or tasks:
            return
        logger.error("a voice service failed", extra={"error": str(event.error)})
        if not isinstance(event.source, llm.LLM):
            state.outcome = "failed" if state.outcome == "no_action" else state.outcome
            return
        turn = sum(
            1 for item in session.history.items if item.type == "message" and item.role == "user"
        )
        if failed_at is None or turn > failed_at + 1:
            failed_at = turn
            session.say("Sorry, that took too long. Can you say it again, please?")
        elif turn > failed_at:
            state.outcome = "failed" if state.outcome == "no_action" else state.outcome
            words = "I am sorry, I have a technical problem. Please call again in a few minutes."
            tasks.add(asyncio.create_task(hang_up(words)))


def _watch_silence(session: AgentSession[CallState], hang_up: HangUp) -> None:
    """Ask once if the caller is still there, then hang up."""
    tasks: set[asyncio.Task[None]] = set()

    async def ask() -> None:
        await session.say("Hello, are you still there?")
        await asyncio.sleep(10)
        await hang_up("I cannot hear you, so I will end the call. Please call again. Goodbye.")

    def stop_asking(_event: object = None) -> None:
        for task in tasks:
            task.cancel()
        tasks.clear()

    session.once("close", stop_asking)

    @session.on("user_state_changed")
    def on_state(event: UserStateChangedEvent) -> None:
        stop_asking()
        if event.new_state == "away":
            tasks.add(asyncio.create_task(ask()))


def _transcript(session: AgentSession[CallState]) -> list[dict[str, str]]:
    return [
        {"role": item.role, "text": item.text_content or ""}
        for item in session.history.items
        if item.type == "message" and item.role in ("user", "assistant")
    ]
