import struct

import aiohttp
import pytest
from aiohttp import web
from livekit.agents import APIConnectOptions, APIError

from tablecall.agent.pocket_tts import PocketTTS, WavHeader

# The length fields are wrong on purpose, as they are when a server is still speaking.
HEADER = (
    b"RIFF\xff\xff\xff\xffWAVEfmt "
    + struct.pack("<IHHIIHH", 16, 1, 1, 24_000, 48_000, 2, 16)
    + b"data\xff\xff\xff\xff"
)


def test_the_header_can_be_cut_anywhere():
    sound = bytes(range(200)) * 4
    whole = HEADER + sound
    for cut in range(1, len(HEADER) + 5):
        header = WavHeader()
        assert header.feed(whole[:cut]) + header.feed(whole[cut:]) == sound
        assert header.sample_rate == 24_000


@pytest.mark.parametrize("answer", [b'{"detail": "not found"}', HEADER.replace(b"WAVE", b"AVI ")])
def test_other_files_are_refused(answer):
    with pytest.raises(ValueError, match="WAV"):
        WavHeader().feed(answer)


@pytest.fixture
async def speak():
    """Runs a small stand-in for `pocket-tts serve`."""
    runners, sessions, forms = [], [], []

    async def start(status: int, chunks: list[bytes]):
        async def handler(request: web.Request) -> web.StreamResponse:
            forms.append(dict(await request.post()))
            response = web.StreamResponse(status=status)
            await response.prepare(request)
            for chunk in chunks:
                await response.write(chunk)
            return response

        app = web.Application()
        app.router.add_post("/tts", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        runners.append(runner)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        sessions.append(aiohttp.ClientSession())
        port = site._server.sockets[0].getsockname()[1]
        return PocketTTS(base_url=f"http://127.0.0.1:{port}", http_session=sessions[0]), forms

    yield start
    for session in sessions:
        await session.close()
    for runner in runners:
        await runner.cleanup()


ONCE = APIConnectOptions(max_retry=0, timeout=2)


async def test_sound_arrives_as_frames(speak):
    second = b"\x01\x00" * 24_000
    tts, forms = await speak(200, [HEADER[:20], HEADER[20:] + second[:999], second[999:]])
    frame = await tts.synthesize("It is 1,450 rupees.", conn_options=ONCE).collect()
    assert frame.duration == pytest.approx(1.0, abs=0.02)
    assert frame.sample_rate == 24_000
    text = "It is one thousand four hundred and fifty rupees."
    assert forms == [{"text": text, "voice_url": "alba"}]


@pytest.mark.parametrize(("status", "chunks"), [(500, [b"broken"]), (200, []), (200, [b"x" * 40])])
async def test_failures_are_errors_livekit_understands(speak, status, chunks):
    tts, _ = await speak(status, chunks)
    with pytest.raises(APIError):
        await tts.synthesize("Hello", conn_options=ONCE).collect()
