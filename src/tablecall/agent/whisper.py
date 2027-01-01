"""LiveKit speech-to-text for OpenAI's Whisper, running on this computer.

Whisper reads a finished piece of sound, while TinyASR already listens during the talk. LiveKit
therefore waits for a pause, and then sends everything since the last one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from functools import lru_cache

import numpy as np
from livekit import rtc
from livekit.agents import (
    NOT_GIVEN,
    APIConnectOptions,
    LanguageCode,
    NotGivenOr,
    stt,
    utils,
)
from livekit.agents.utils import AudioBuffer

SAMPLE_RATE = 16_000


@lru_cache(maxsize=1)
def load(size: str):
    """The model, once per process. The first time downloads it. A benchmark run that compares
    several sizes keeps only the newest one in memory."""
    # Imported here, because it takes a second and TinyASR does not need it.
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8")


class WhisperSTT(stt.STT):
    def __init__(self, size: str, *, language: str = "en", keyterms: Sequence[str] = ()) -> None:
        """`keyterms`: names that the caller may say, such as dishes and towns."""
        super().__init__(
            capabilities=stt.STTCapabilities(streaming=False, interim_results=False),
        )
        self._size = size
        self._language = language
        # Whisper takes this for the text before the call, and then prefers the same words.
        self._before = f"A call to {', '.join(keyterms)}." if keyterms else None

    @property
    def model(self) -> str:
        return f"whisper-{self._size}"

    @property
    def provider(self) -> str:
        return "OpenAI, on this computer"

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        text = await asyncio.to_thread(self._read, rtc.combine_audio_frames(buffer))
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            request_id=utils.shortuuid(),
            alternatives=[stt.SpeechData(language=LanguageCode(self._language), text=text)],
        )

    def _read(self, frame: rtc.AudioFrame) -> str:
        if frame.sample_rate != SAMPLE_RATE:
            resampler = rtc.AudioResampler(
                frame.sample_rate, SAMPLE_RATE, num_channels=frame.num_channels
            )
            frame = rtc.combine_audio_frames([*resampler.push(frame), *resampler.flush()])
        sound = np.frombuffer(frame.data, dtype=np.int16).reshape(-1, frame.num_channels)
        # Without the text of the sentence before, a mistake does not repeat itself.
        segments, _ = load(self._size).transcribe(
            sound.mean(axis=1, dtype=np.float32) / 32768,
            language=self._language,
            beam_size=1,
            initial_prompt=self._before,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return " ".join(segment.text.strip() for segment in segments)
