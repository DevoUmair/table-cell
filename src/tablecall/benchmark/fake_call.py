"""A call without LiveKit's servers: a guest from recordings, and a loudspeaker that only counts."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Sequence
from typing import NoReturn

from livekit import rtc
from livekit.agents import AgentSession, ConversationItemAddedEvent, ErrorEvent, llm
from livekit.agents.voice import io

from ..agent.restaurant_agent import RestaurantAgent
from ..agent.state import CallState
from ..agent.stopwatch import Stopwatch
from ..bookings import Booking, BookingService
from ..calls import CallLog
from ..measure import Turn
from ..orders import Order, OrderService
from .score import Sentence, word_errors

SAMPLE_RATE = 16_000
FRAME = 0.02
# After this long, a setup counts as broken.
PATIENCE = 45.0
# A sentence with a pause in it can become two turns, so wait a moment for the second one.
SETTLED = 1.5


class NoAnswer(Exception):
    """The agent did not answer, in words for the person who runs the benchmark."""

    # The answers before it. They were measured as well as any other.
    turns: Sequence[Turn] = ()


class OnlyLooking(BookingService):
    """The real rules and the real database, but nothing can be saved."""

    async def create(self, **_: object) -> Booking:
        self._refuse()

    async def change(self, *_: object, **__: object) -> Booking:
        self._refuse()

    async def cancel(self, *_: object) -> Booking:
        self._refuse()

    def _refuse(self) -> NoReturn:
        raise RuntimeError("a benchmark run does not save bookings")


class NoOrders(OrderService):
    async def place(self, **_: object) -> Order:
        raise RuntimeError("a benchmark run does not save orders")


class NoMessages(CallLog):
    async def leave_message(self, **_: object) -> None:
        return None


class Recordings(io.AudioInput):
    """The guest. Sends sound at the speed of a real talk, and silence in between."""

    def __init__(self) -> None:
        super().__init__(label="recorded guest")
        self._waiting: deque[bytes] = deque()
        self._due: float | None = None

    def say(self, sound: bytes) -> None:
        size = int(SAMPLE_RATE * FRAME) * 2
        pieces = [sound[at : at + size] for at in range(0, len(sound), size)]
        self._waiting.extend(piece.ljust(size, b"\0") for piece in pieces)

    @property
    def talking(self) -> bool:
        return bool(self._waiting)

    async def __anext__(self) -> rtc.AudioFrame:
        now = time.perf_counter()
        self._due = max(self._due or now, now - 0.5) + FRAME
        await asyncio.sleep(max(0.0, self._due - now))
        samples = int(SAMPLE_RATE * FRAME)
        data = self._waiting.popleft() if self._waiting else bytes(samples * 2)
        return rtc.AudioFrame(data, SAMPLE_RATE, 1, samples)


class Counter(io.AudioOutput):
    """Notes when the first sound arrives. The rest is over at once, so a run takes less time."""

    def __init__(self) -> None:
        super().__init__(label="counter", capabilities=io.AudioOutputCapabilities(pause=False))
        self._length = 0.0
        self.started = False

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if not self._length:
            self.on_playback_started(created_at=time.time())
            self.started = True
        self._length += frame.duration

    def flush(self) -> None:
        super().flush()
        self._end(interrupted=False)

    def clear_buffer(self) -> None:
        self._end(interrupted=True)

    def _end(self, *, interrupted: bool) -> None:
        if self._length:
            length, self._length = self._length, 0.0
            self.on_playback_finished(playback_position=length, interrupted=interrupted)


async def play(
    session: AgentSession[CallState],
    state: CallState,
    *,
    stt_model: str,
    tts_model: str,
    sentences: Sequence[Sentence],
    pause: float = 0,
) -> list[Turn]:
    """Let the guest say every sentence, each one after the answer to the one before.

    `pause` is a wait before each sentence, for a model with a small limit per minute.
    """
    guest = Recordings()
    session.input.audio = guest
    session.output.audio = loudspeaker = Counter()
    watch = Stopwatch(session, source="benchmark", stt_model=stt_model, tts_model=tts_model)
    heard: list[str] = []
    problem: list[str] = []

    @session.on("conversation_item_added")
    def on_item(event: ConversationItemAddedEvent) -> None:
        if isinstance(event.item, llm.ChatMessage) and event.item.role == "user":
            heard.append(event.item.text_content or "")

    @session.on("error")
    def on_error(event: ErrorEvent) -> None:
        if not getattr(event.error, "recoverable", True):
            cause = getattr(event.error, "error", event.error)
            problem.append(getattr(cause, "message", None) or str(cause))

    async def quiet(turns_before: int) -> None:
        """Until there is an answer, it is over, and nothing else comes."""
        since = None
        while since is None or time.perf_counter() - since < SETTLED:
            if problem:
                raise NoAnswer(problem[0])
            done = (
                loudspeaker.started
                and len(watch.turns) > turns_before
                and session.agent_state == "listening"
                and session.user_state != "speaking"
                and not guest.talking
            )
            since = (since or time.perf_counter()) if done else None
            await asyncio.sleep(0.05)

    async def talk() -> None:
        await session.start(RestaurantAgent(state), record=False)
        try:
            async with asyncio.timeout(PATIENCE):
                # The guest hears the greeting first.
                await quiet(-1)
        except TimeoutError:
            raise NoAnswer("the voice did not start") from None
        for number, sentence in enumerate(sentences, 1):
            await asyncio.sleep(pause)
            before = len(watch.turns)
            heard.clear()
            guest.say(sentence.sound())
            try:
                async with asyncio.timeout(PATIENCE):
                    await quiet(before)
            except TimeoutError:
                raise NoAnswer(f"no answer to sentence {number}") from None
            watch.turns[-1].word_errors = word_errors(sentence, " ".join(heard))

    async with session:
        try:
            await talk()
        except NoAnswer as stopped:
            stopped.turns = watch.turns
            raise
    return watch.turns
