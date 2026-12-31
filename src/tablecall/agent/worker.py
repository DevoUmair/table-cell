"""Answers calls: joins the room, sets up the voice, and cleans up when the call ends."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from statistics import median
from typing import Any

from livekit import rtc
from livekit.agents import (
    AgentServer,
    AgentSession,
    ConversationItemAddedEvent,
    ErrorEvent,
    JobContext,
    JobProcess,
    UserStateChangedEvent,
    llm,
    tts,
)
from livekit.agents.voice.room_io import RoomOptions
from livekit.plugins import openai, silero, tinyasr
from pydantic import SecretStr

from .. import db
from ..bookings import BookingService, normalise_phone
from ..calls import CallLog, Channel
from ..restaurant import Restaurant
from ..settings import Settings, get_settings
from .booking_agent import BookingAgent
from .chat_model import ChatModel
from .pocket_tts import PocketTTS
from .state import CallState

logger = logging.getLogger("tablecall.agent")

LANGUAGE = "en"
settings = get_settings()

HangUp = Callable[[str], Coroutine[Any, Any, None]]


def load_models(process: JobProcess) -> None:
    """Runs before a call arrives, so that no caller waits for a model to load."""
    tinyasr.load(LANGUAGE)
    process.userdata["vad"] = silero.VAD.load()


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
    first = chat_model(
        settings.llm_base_url,
        settings.llm_model,
        settings.llm_api_key,
        settings.llm_reasoning_effort,
    )
    if not (settings.llm_fallback_model and settings.llm_fallback_base_url):
        return first
    second = chat_model(
        settings.llm_fallback_base_url,
        settings.llm_fallback_model,
        settings.llm_fallback_api_key,
        settings.llm_fallback_reasoning_effort,
    )
    return llm.FallbackAdapter([first, second], attempt_timeout=6)


def chat_model(base_url: str, model: str, key: SecretStr, effort: str | None) -> ChatModel:
    # A strict schema demands every detail in every call. Models leave out what the caller has not
    # said, as they are told to, and Groq then refuses the whole answer.
    options: dict[str, Any] = {"_strict_tool_schema": False}
    if effort:
        options["reasoning_effort"] = effort
    # Google ignores a temperature now, and says that later models will refuse it.
    if "generativelanguage.googleapis.com" not in base_url:
        options |= {"temperature": 0.2, "parallel_tool_calls": False}
    return ChatModel(
        base_url=base_url, model=model, api_key=key.get_secret_value() or "not-needed", **options
    )


def build_tts(settings: Settings) -> tts.TTS:
    if settings.tts_provider == "kokoro":
        return openai.TTS(
            model="kokoro",
            voice=settings.kokoro_voice,
            base_url=settings.kokoro_url,
            api_key="not-needed",
            response_format="pcm",
        )
    return PocketTTS(base_url=settings.pocket_tts_url, voice=settings.pocket_tts_voice)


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
        log=log,
        transfer=transfer if on_phone and settings.staff_phone else None,
    )
    await log.start(state.call_id, caller_phone=caller_phone, channel=channel)

    session: AgentSession[CallState] = AgentSession(
        userdata=state,
        stt=tinyasr.STT(language=LANGUAGE, keyterms=[restaurant.name]),
        llm=build_llm(settings),
        tts=build_tts(settings),
        vad=ctx.proc.userdata["vad"],
        turn_handling={
            # Both decisions are made on this machine, so no audio leaves it.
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

    async def clean_up() -> None:
        try:
            await log.finish(
                state.call_id,
                outcome=state.outcome,
                median_delay=median(state.delays) if state.delays else None,
                transcript=_transcript(session) if settings.store_transcripts else None,
            )
        finally:
            await pool.close()

    ctx.add_shutdown_callback(clean_up)

    async def hang_up(words: str) -> None:
        await session.say(words, allow_interruptions=False)
        await ctx.delete_room()
        ctx.shutdown(reason="agent hung up")

    _watch_delays(session, state)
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
    await session.start(
        agent=BookingAgent(state),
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


def _watch_delays(session: AgentSession[CallState], state: CallState) -> None:
    """Keep the wait between the guest's last word and the agent's first sound."""

    @session.on("conversation_item_added")
    def on_item(event: ConversationItemAddedEvent) -> None:
        if isinstance(event.item, llm.ChatMessage):
            delay = event.item.metrics.get("e2e_latency")
            if delay is not None:
                state.delays.append(delay)


def _watch_errors(session: AgentSession[CallState], state: CallState, hang_up: HangUp) -> None:
    """If the language model stays down, say so instead of leaving the caller in silence."""
    tasks: set[asyncio.Task[None]] = set()

    @session.on("error")
    def on_error(event: ErrorEvent) -> None:
        if getattr(event.error, "recoverable", True) or tasks:
            return
        logger.error("a voice service failed", extra={"error": str(event.error)})
        state.outcome = "failed" if state.outcome == "no_action" else state.outcome
        if isinstance(event.source, llm.LLM):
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
