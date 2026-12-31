"""What each service is sent when one model takes over from the other."""

import json

import pytest
from aiohttp import web
from livekit.agents import llm
from pydantic import SecretStr

from tablecall.agent.chat_model import ChatModel


@pytest.fixture
async def service():
    """A stand-in for a model service that remembers what it was sent."""
    seen: list[dict] = []

    async def complete(request: web.Request) -> web.Response:
        seen.append(await request.json())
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
    from tablecall.agent.booking_agent import BookingAgent
    from tablecall.agent.worker import chat_model

    address, seen = service
    context = llm.ChatContext.empty()
    context.add_message(role="user", content="A table?")
    model = chat_model(address + path, "m", SecretStr("x"), "low")
    note_details = object.__new__(BookingAgent).note_details
    await model.chat(chat_ctx=context, tools=[note_details]).collect()
    [tool] = seen[0]["tools"]
    assert tool["function"]["name"] == "note_details"
    assert not tool["function"].get("strict") and not tool["function"]["parameters"].get("required")
