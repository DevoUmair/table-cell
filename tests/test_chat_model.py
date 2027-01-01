"""What each service is sent when one model takes over from the other."""

import json

import pytest
from aiohttp import web
from livekit.agents import llm
from pydantic import SecretStr

from tablecall.agent.chat_model import ChatModel
from tablecall.settings import Settings


@pytest.fixture
async def service():
    """A stand-in for a model service that remembers what it was sent."""
    seen: list[dict] = []

    async def complete(request: web.Request) -> web.Response:
        seen.append({"path": request.path, **await request.json()})
        if request.path.startswith("/used-up"):
            return web.json_response({"error": {"message": "quota"}}, status=429)
        chunk = {
            "id": "1", "object": "chat.completion.chunk", "created": 1, "model": "m",
            "choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}],
        }  # fmt: skip
        body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
        return web.Response(text=body, content_type="text/event-stream")

    app = web.Application()
    app.router.add_post("/{path:.*}", complete)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    yield f"http://127.0.0.1:{runner.addresses[0][1]}", seen
    await runner.cleanup()


@pytest.mark.parametrize(
    ("gemini", "signature", "sent"),
    [
        (True, None, "skip_thought_signature_validator"),
        (True, "from-gemini", "from-gemini"),
        (False, "from-gemini", None),
        (False, None, None),
    ],
)
async def test_tool_calls_are_signed_only_for_gemini(service, gemini, signature, sent):
    address, seen = service
    extra = {"google": {"thought_signature": signature}} if signature else {}
    context = llm.ChatContext.empty()
    context.add_message(role="user", content="A table?")
    context.items += [
        llm.FunctionCall(call_id="1", name="find", arguments="{}", extra=extra),
        llm.FunctionCallOutput(call_id="1", name="find", output="Yes", is_error=False),
    ]
    path = "/generativelanguage.googleapis.com" if gemini else "/v1"
    model = ChatModel(base_url=address + path, model="m", api_key="x")
    answer = await model.chat(chat_ctx=context).collect()
    assert answer.text == "Hi"
    [call] = seen[0]["messages"][1]["tool_calls"]
    assert call.get("extra_content", {}).get("google", {}).get("thought_signature") == sent
    assert context.items[1].extra == extra


@pytest.mark.parametrize("path", ["/v1", "/generativelanguage.googleapis.com"])
async def test_a_model_may_leave_out_what_the_caller_has_not_said(service, path):
    """Groq refuses an answer without every detail when the tool says that all are required."""
    from tablecall.agent.booking_tools import note_details
    from tablecall.agent.worker import chat_model

    address, seen = service
    context = llm.ChatContext.empty()
    context.add_message(role="user", content="A table?")
    model = chat_model(address + path, "m", SecretStr("x"), "low")
    await model.chat(chat_ctx=context, tools=[note_details]).collect()
    [tool] = seen[0]["tools"]
    assert tool["function"]["name"] == "note_details"
    assert not tool["function"].get("strict") and not tool["function"]["parameters"].get("required")


@pytest.mark.parametrize("openrouter_answers", [True, False])
async def test_openrouter_takes_over_from_gemini_and_groq_from_openrouter(
    service, monkeypatch, openrouter_answers
):
    from tablecall.agent.worker import build_llm

    address, seen = service
    start = "" if openrouter_answers else "/used-up"
    monkeypatch.setattr("tablecall.settings.OPENROUTER_URL", f"{address}{start}/openrouter.ai")
    settings = Settings(
        _env_file=None,
        llm_base_url=f"{address}/used-up/gemini",
        llm_spare_models="none",
        openrouter_api_key="key",
        openrouter_chat_model="some/model:free",
        llm_fallback_base_url=f"{address}/groq",
        llm_fallback_model="last",
        llm_fallback_reasoning_effort="low",
        llm_fallback_spare_models="none",
    )
    context = llm.ChatContext.empty()
    context.add_message(role="user", content="A table?")
    model = build_llm(settings)
    answer = await model.chat(chat_ctx=context).collect()
    await model.aclose()
    assert answer.text == "Hi"
    # The adapter also asks a failed model again in the background, to see if it is back.
    asked = list(dict.fromkeys(one["model"] for one in seen))
    expected = ["gemini-3.5-flash-lite", "some/model:free", "last"]
    assert asked == (expected[:2] if openrouter_answers else expected)
    second = next(one for one in seen if one["model"] == "some/model:free")
    assert second["reasoning"] == {"effort": "none"} and "reasoning_effort" not in second
    if not openrouter_answers:
        last = next(one for one in seen if one["model"] == "last")
        assert last["reasoning_effort"] == "low" and "reasoning" not in last
