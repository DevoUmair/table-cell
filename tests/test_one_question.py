"""The agent's turn ends at its first question, whatever the model sends."""

from __future__ import annotations

import pytest
from livekit.agents import llm

from tablecall.agent.one_question import MAX_LETTERS, one_question

TOOL = llm.FunctionToolCall(name="find_booking", arguments="{}", call_id="1")


async def spoken(*parts: str | llm.FunctionToolCall) -> tuple[str, int]:
    """Returns the words that reach the voice, and the number of tool calls."""

    async def reply():
        for part in parts:
            if isinstance(part, str):
                delta = llm.ChoiceDelta(content=part)
            else:
                delta = llm.ChoiceDelta(tool_calls=[part])
            yield llm.ChatChunk(id="1", delta=delta)
        yield llm.ChatChunk(id="1", usage=None)

    words, tools = "", 0
    async for chunk in one_question(reply()):
        if isinstance(chunk, str):
            words += chunk
        elif chunk.delta:
            words += chunk.delta.content or ""
            tools += len(chunk.delta.tool_calls)
    return words, tools


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (["It is booked. ", "Goodbye."], ("It is booked. Goodbye.", 0)),
        (["Yes, we ", "do. What ", "time?"], ("Yes, we do. What time?", 0)),
        (["What time?", "And how many people?"], ("What time?", 0)),
        (["What time? And how many people?"], ("What time?", 0)),
        (["What time?", "....", "..."], ("What time?", 0)),
        (["What time?", " I will wait.", TOOL], ("What time?", 0)),
        (["....", "..."], ("", 0)),
        # The tool's answer comes next, so a question before it would be a second one.
        (["One moment. Is it for Friday?", TOOL], ("One moment. ", 1)),
        (["Let me look", TOOL, "Found it!"], ("Let me look", 1)),
    ],
)
async def test_what_is_spoken(parts, expected):
    assert await spoken(*parts) == expected


async def test_a_reply_without_a_question_is_not_endless():
    words, _ = await spoken(*["I am still here. "] * 200)
    assert MAX_LETTERS < len(words) < MAX_LETTERS + 40


async def test_a_sentence_is_spoken_before_the_next_one_is_written():
    async def reply():
        yield llm.ChatChunk(id="1", delta=llm.ChoiceDelta(content="Yes, there is. "))
        raise AssertionError("the first sentence did not come out in time")

    chunks = one_question(reply())
    assert (await anext(chunks)).delta.content == "Yes, there is. "
    await chunks.aclose()
