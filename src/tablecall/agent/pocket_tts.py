"""LiveKit text-to-speech for Kyutai's Pocket TTS.

Pocket TTS runs as its own small server (`pocket-tts serve`), so its model is loaded once and
shared by every call. The server answers with a WAV file that it sends while it is still
speaking. This class strips the WAV header and passes the sound on as it arrives.
"""

from __future__ import annotations

import struct

import aiohttp
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    APIConnectionError,
    APIConnectOptions,
    APIStatusError,
    APITimeoutError,
    tts,
    utils,
)

from ..speech import spell_numbers

SAMPLE_RATE = 24_000


class PocketTTS(tts.TTS):
    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8001",
        voice: str = "alba",
        http_session: aiohttp.ClientSession | None = None,
    ) -> None:
        # Not a streaming input, so LiveKit cuts the answer into sentences and sends each one.
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=SAMPLE_RATE,
            num_channels=1,
        )
        self._url = base_url.rstrip("/") + "/tts"
        self._voice = voice
        self._http_session = http_session

    @property
    def model(self) -> str:
        return "pocket-tts"

    @property
    def provider(self) -> str:
        return "Kyutai"

    def _session(self) -> aiohttp.ClientSession:
        if self._http_session is None:
            self._http_session = utils.http_context.http_session()
        return self._http_session

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> _PocketStream:
        return _PocketStream(tts=self, input_text=text, conn_options=conn_options)


class _PocketStream(tts.ChunkedStream):
    _tts: PocketTTS

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        timeout = aiohttp.ClientTimeout(
            total=60, sock_connect=self._conn_options.timeout, sock_read=15
        )
        # The voice reads "4,550" wrongly, but never the words for it.
        form = {"text": spell_numbers(self.input_text), "voice_url": self._tts._voice}
        try:
            async with self._tts._session().post(
                self._tts._url, data=form, timeout=timeout
            ) as response:
                if response.status != 200:
                    raise APIStatusError(
                        "Pocket TTS refused the text",
                        status_code=response.status,
                        body=(await response.text())[:300],
                    )
                header = WavHeader()
                started = False
                async for chunk in response.content.iter_any():
                    sound = header.feed(chunk)
                    if header.sample_rate and not started:
                        started = True
                        output_emitter.initialize(
                            request_id=utils.shortuuid(),
                            sample_rate=header.sample_rate,
                            num_channels=1,
                            mime_type="audio/pcm",
                        )
                    if sound:
                        output_emitter.push(sound)
                if not started:
                    raise APIConnectionError("Pocket TTS sent no sound")
                output_emitter.flush()
        except TimeoutError as error:
            raise APITimeoutError() from error
        except (aiohttp.ClientError, ValueError) as error:
            raise APIConnectionError(f"Pocket TTS failed: {error}") from error


class WavHeader:
    """Reads a WAV header that may be cut anywhere, then lets the sound through.

    The length fields are ignored: the server cannot know them before it has finished.
    """

    def __init__(self) -> None:
        self.sample_rate = 0
        self._buffer = b""
        self._in_sound = False

    def feed(self, chunk: bytes) -> bytes:
        if self._in_sound:
            return chunk
        self._buffer += chunk
        if len(self._buffer) < 12:
            return b""
        if self._buffer[:4] != b"RIFF" or self._buffer[8:12] != b"WAVE":
            raise ValueError("the answer is not a WAV file")
        position = 12
        while len(self._buffer) >= position + 8:
            name = self._buffer[position : position + 4]
            size = struct.unpack_from("<I", self._buffer, position + 4)[0]
            body = position + 8
            if name == b"data":
                if not self.sample_rate:
                    raise ValueError("the WAV file has no format")
                self._in_sound = True
                sound, self._buffer = self._buffer[body:], b""
                return sound
            if len(self._buffer) < body + size:
                break
            if name == b"fmt ":
                kind, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", self._buffer, body)
                if (kind, channels, bits) != (1, 1, 16):
                    raise ValueError("expected 16-bit mono sound")
                self.sample_rate = rate
            position = body + size + size % 2
        return b""
