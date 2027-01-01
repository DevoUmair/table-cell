"""The measuring itself: scoring, Whisper, and a whole benchmark call with stand-in models."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from livekit import rtc
from livekit.agents import APIError, tts
from livekit.plugins import silero

from tablecall.agent import whisper, worker
from tablecall.agent.state import CallState
from tablecall.agent.worker import build_session
from tablecall.benchmark.fake_call import NoAnswer, NoMessages, NoOrders, OnlyLooking, play
from tablecall.benchmark.score import SENTENCES, word_errors
from tablecall.measure import Turn, TurnLog, now
from tablecall.settings import Settings

from .scripted_llm import Call, ScriptedLLM

HALF_PAST = SENTENCES[2]


@pytest.mark.parametrize(
    ("sentence", "heard", "wrong"),
    [
        (HALF_PAST, "Half past seven, in the evening!", 0),
        (HALF_PAST, "7:30 in the evening.", 0),
        (HALF_PAST, "Half by seven in the evening", 1 / 6),
        (HALF_PAST, "", 1),
        (SENTENCES[5], "077 123 4567", 0),
        (SENTENCES[5], "0771234568.", 1),
        (SENTENCES[4], "my name is Naimo Perera", 1 / 5),
        (SENTENCES[1], "next Saturday please thank you so much", 4 / 3),
    ],
)
def test_wrong_words_are_counted(sentence, heard, wrong):
    assert word_errors(sentence, heard) == pytest.approx(wrong)


def test_every_recording_can_be_played():
    for sentence in SENTENCES:
        seconds = len(sentence.sound()) / 2 / 16_000
        assert 0.5 < seconds < 10, sentence.file


class HeardByWhisper:
    """Stands in for the model, and keeps the sound that it was given."""

    def __init__(self, text: str) -> None:
        self.text, self.sounds = text, []

    def transcribe(self, sound, **_):
        self.sounds.append(sound)
        return [SimpleNamespace(text=f" {part}") for part in self.text.split("|")], None


@pytest.fixture
def heard(monkeypatch):
    model = HeardByWhisper("I would like|to book a table.")
    monkeypatch.setattr(whisper, "load", lambda _size: model)
    return model


async def test_whisper_gets_the_sound_in_its_own_format(heard):
    # One second of stereo at 48 kHz, half of the loudest value.
    samples = np.full((48_000, 2), 16_384, dtype=np.int16)
    frame = rtc.AudioFrame(samples.tobytes(), 48_000, 2, 48_000)
    event = await whisper.WhisperSTT("base.en").recognize(frame)
    assert event.alternatives[0].text == "I would like to book a table."
    [sound] = heard.sounds
    assert sound.dtype == np.float32 and sound.ndim == 1
    assert len(sound) == pytest.approx(16_000, abs=400)
    assert np.median(sound) == pytest.approx(0.5, abs=0.02)


class Beep(tts.TTS):
    """A voice that says everything as one second of sound."""

    def __init__(self, *, broken: bool = False) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False), sample_rate=16_000, num_channels=1
        )
        self.broken = broken

    def synthesize(self, text, *, conn_options=None):
        return _Beep(tts=self, input_text=text, conn_options=conn_options)


class _Beep(tts.ChunkedStream):
    async def _run(self, output_emitter):
        if self._tts.broken:
            raise APIError("the voice is switched off", retryable=False)
        output_emitter.initialize(
            request_id="beep", sample_rate=16_000, num_channels=1, mime_type="audio/pcm"
        )
        output_emitter.push(b"\1\0" * 16_000)
        output_emitter.flush()


@pytest.fixture
def guest_call(pool, restaurant, heard, monkeypatch):
    """Runs a benchmark call in which only the three models are replaced."""

    async def run(model: ScriptedLLM, voice: Beep, sentences=SENTENCES[:1]) -> list[Turn]:
        monkeypatch.setattr("tablecall.agent.worker.build_tts", lambda *_: voice)
        settings = Settings(_env_file=None, stt_model="whisper-base.en")
        state = CallState(
            "benchmark",
            "browser",
            None,
            OnlyLooking(pool, restaurant),
            NoOrders(pool, restaurant),
            NoMessages(pool),
        )
        session = build_session(settings, state, silero.VAD.load(), model=model)
        return await play(
            session,
            state,
            stt_model=settings.stt_model,
            tts_model=settings.tts_model,
            sentences=sentences,
        )

    return run


async def test_every_part_of_an_answer_is_timed(guest_call, pool):
    model = ScriptedLLM()
    # Two requests for one answer: a tool first, then the words.
    look = Call("check_tables", day="2027-01-02", party_size=2)
    model.script.extend([look, "What time suits you?"])
    [turn] = await guest_call(model, Beep())

    assert (turn.source, turn.stt_model, turn.tts_model) == (
        "benchmark",
        "whisper-base.en",
        "pocket-tts",
    )
    assert turn.word_errors == 0
    # The agent waits at least this long, to be sure that the guest has finished.
    assert turn.turn_after >= 0.6 and turn.words_after > 0
    assert turn.turn_after + turn.ttft + turn.ttfa <= turn.answer_after < 5
    assert turn.stt_time > 0 and 1 < turn.stt_sound < 5
    assert turn.ttft <= turn.llm_time and turn.llm_model
    assert turn.tts_sound == pytest.approx(1, abs=0.1)

    await TurnLog(pool).save([turn])
    [row] = await TurnLog(pool).recent(days=1)
    assert row["answer_after"] == pytest.approx(turn.answer_after)
    assert await pool.fetchval("SELECT count(*) FROM calls") == 0


async def test_a_broken_voice_ends_the_run_with_its_reason(guest_call):
    with pytest.raises(NoAnswer, match="the voice is switched off"):
        await guest_call(ScriptedLLM(), Beep(broken=True))


async def test_the_answers_before_a_failure_are_kept(guest_call):
    model = ScriptedLLM()
    model.script.extend(["Of course.", APIError("no quota left", retryable=False)])
    with pytest.raises(NoAnswer, match="no quota left") as stopped:
        await guest_call(model, Beep(), SENTENCES[:2])
    [turn] = stopped.value.turns
    assert turn.answer_after > 0


async def test_a_benchmark_cannot_save_a_booking(pool, restaurant, at):
    service = OnlyLooking(pool, restaurant)
    for attempt in (
        service.create(guest_name="N", phone=None, party_size=2, starts_at=at(2, 19)),
        service.change(1, party_size=2),
        service.cancel(1),
    ):
        with pytest.raises(RuntimeError, match="does not save"):
            await attempt
    assert await pool.fetchval("SELECT count(*) FROM bookings") == 0


async def test_the_call_page_hears_which_models_answer():
    shown = {}

    async def set_attributes(changes):
        shown.update(changes)

    room = SimpleNamespace(local_participant=SimpleNamespace(set_attributes=set_attributes))
    session, stopwatch = rtc.EventEmitter(), SimpleNamespace(turns=[])
    await worker._show_models(room, session, stopwatch)
    chosen = worker.settings
    assert shown == {"stt": chosen.stt_model, "llm": chosen.llm_model, "tts": chosen.tts_model}

    # The second model takes over in the middle of the call.
    stopwatch.turns.append(answer(llm_model="second"))
    session.emit("agent_state_changed", SimpleNamespace(new_state="listening"))
    await asyncio.sleep(0)
    assert shown["llm"] == "second" and shown["stt"] == chosen.stt_model


def answer(*, days_ago: float = 0, **changes) -> Turn:
    values = {
        "source": "call",
        "call_id": None,
        "stt_model": "tinyasr",
        "llm_model": "gemini",
        "tts_model": "pocket-tts",
        "at": now() - timedelta(days=days_ago),
    }
    return Turn(**values | changes)


async def test_old_answers_can_be_left_out(pool):
    log = TurnLog(pool)
    await log.save([])
    await log.save([answer(days_ago=40), answer(days_ago=3, ttft=0.5), answer()])
    assert len(await log.recent(days=None)) == 3
    newest, older = await log.recent(days=30)
    assert (newest["ttft"], older["ttft"]) == (None, 0.5)
    assert len(await log.recent(days=None, limit=1)) == 1
