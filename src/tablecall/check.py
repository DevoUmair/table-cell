"""`tablecall check`: does every key and service in .env work? It never prints a key."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import aiohttp
from livekit import api
from livekit.agents import APIConnectOptions, APIStatusError, function_tool, llm
from pydantic import SecretStr, ValidationError

from . import db
from .restaurant import Restaurant
from .settings import GROQ, GROQ_URL, Settings, get_settings


class Problem(Exception):
    """Something the owner of .env can fix, said in words."""


async def run() -> bool:
    try:
        settings = get_settings()
    except ValidationError as error:
        for mistake in error.errors(include_input=False, include_url=False):
            print(f"FAIL  .env: {mistake['msg'].removeprefix('Value error, ')}")
        return False

    checks: list[tuple[str, Callable[[Settings], Awaitable[str]]]] = [
        ("Staff page", _staff_page),
        ("Database", _database),
        ("LiveKit", _livekit),
        ("Speech recognition", _hearing),
        ("Voice", _voice),
        ("Language model", _first_model),
        ("Fallback model", _second_model),
    ]
    passed = True
    for name, check in checks:
        try:
            print(f"OK    {name}: {await check(settings)}")
        except Problem as problem:
            passed = False
            print(f"FAIL  {name}: {problem}")
        except Exception as error:
            # Only the kind of error: its text can hold an address with a password in it.
            passed = False
            print(f"FAIL  {name}: {type(error).__name__}")
    print("\nEverything works." if passed else "\nFix the lines with FAIL, then run this again.")
    return passed


async def _staff_page(settings: Settings) -> str:
    if not settings.staff_password.get_secret_value():
        raise Problem("STAFF_PASSWORD is empty")
    if len(settings.session_secret.get_secret_value()) < 32:
        raise Problem("SESSION_SECRET needs 32 characters or more")
    if settings.secure_cookies:
        return "the sign-in needs HTTPS. On your own computer, set SECURE_COOKIES=false"
    return "password and secret are set"


async def _database(settings: Settings) -> str:
    try:
        pool = await db.connect(settings.database_url, max_size=1)
    except Exception as error:
        raise Problem(f"cannot connect with DATABASE_URL ({type(error).__name__})") from error
    try:
        await db.prepare(pool, Restaurant.load(settings.restaurant_file))
        tables = await pool.fetchval("SELECT count(*) FROM dining_tables WHERE active")
    finally:
        await pool.close()
    return f"connected, {tables} restaurant tables"


async def _livekit(settings: Settings) -> str:
    async with api.LiveKitAPI(
        settings.livekit_url,
        settings.livekit_api_key,
        settings.livekit_api_secret.get_secret_value(),
    ) as client:
        try:
            await client.room.list_rooms(api.ListRoomsRequest())
        except api.TwirpError as error:
            raise Problem(f"refused the key or the secret ({error.code})") from error
        except aiohttp.ClientError as error:
            raise Problem("cannot reach LIVEKIT_URL") from error
    return "the key works"


async def _hearing(settings: Settings) -> str:
    name = settings.stt_model
    if name.startswith(GROQ):
        if not (key := settings.groq_key()):
            raise Problem("STT_API_KEY is empty, and no language model in .env has a Groq key")
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session,
            session.get(
                f"{GROQ_URL}/models/{name.removeprefix(GROQ)}",
                headers={"Authorization": f"Bearer {key}"},
            ) as answer,
        ):
            if answer.status in (401, 403):
                raise Problem("Groq refused the key")
            if answer.status != 200:
                raise Problem(f"Groq does not know {name.removeprefix(GROQ)}")
        return f"{name}, so the sound of the calls goes to Groq"
    if name != "tinyasr":
        from faster_whisper import available_models

        if name.removeprefix("whisper-") not in available_models():
            sizes = ", ".join(f"whisper-{size}" for size in ("tiny.en", "base.en", "small.en"))
            raise Problem(f"there is no {name}. Use one of {sizes}")
    return f"{name}, on this computer"


async def _voice(settings: Settings) -> str:
    if settings.tts_model != "pocket-tts":
        return f"{settings.tts_model} is not checked, because it is not Pocket TTS"
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(settings.pocket_tts_url.rstrip("/") + "/health") as answer,
        ):
            answer.raise_for_status()
    except (aiohttp.ClientError, TimeoutError) as error:
        raise Problem("Pocket TTS is not running. Start it in its own window") from error
    return "Pocket TTS is running"


async def _first_model(settings: Settings) -> str:
    return await _model(
        settings.llm_base_url,
        settings.llm_model,
        settings.llm_api_key,
        settings.llm_reasoning_effort,
    )


async def _second_model(settings: Settings) -> str:
    if not (settings.llm_fallback_base_url and settings.llm_fallback_model):
        return "none is set, which is allowed"
    return await _model(
        settings.llm_fallback_base_url,
        settings.llm_fallback_model,
        settings.llm_fallback_api_key,
        settings.llm_fallback_reasoning_effort,
    )


@function_tool
async def free_tables(day: str) -> str:
    """Look up how many tables are free on a day."""
    return "3 tables are free."


async def _model(url: str, name: str, key: SecretStr, effort: str | None) -> str:
    """Ask for a tool call, and then continue a turn that another model began."""
    # Imported here, because the agent takes a few seconds to load.
    from .agent.worker import chat_model

    if not key.get_secret_value():
        raise Problem("the API key is empty")
    model = chat_model(url, name, key, effort)
    question = llm.ChatContext.empty()
    question.add_message(role="system", content="Use the tool before you answer.")
    question.add_message(role="user", content="How many tables are free on Saturday?")
    answered = question.copy()
    answered.items += [
        llm.FunctionCall(call_id="call_1", name="free_tables", arguments='{"day": "Saturday"}'),
        llm.FunctionCallOutput(
            call_id="call_1", name="free_tables", output="3 tables are free.", is_error=False
        ),
    ]
    try:
        first = await _ask(model, question)
        second = await _ask(model, answered)
    except APIStatusError as error:
        hint = {
            400: "refused the request or the key",
            401: "refused the key",
            403: "refused the key",
            404: f"does not know the model {name}",
            429: "the free quota is used up for now",
        }.get(error.status_code, "answered with an error")
        raise Problem(f"{hint} (HTTP {error.status_code})") from error
    finally:
        await model.aclose()
    if not first.tool_calls:
        raise Problem(f"{name} answered without using the tool, so it cannot book")
    if not second.text:
        raise Problem(f"{name} gave no answer after the tool")
    return f"{name} answers and uses tools"


async def _ask(model: llm.LLM, context: llm.ChatContext) -> llm.CollectedResponse:
    once = APIConnectOptions(max_retry=0, timeout=20)
    return await model.chat(chat_ctx=context, tools=[free_tables], conn_options=once).collect()
