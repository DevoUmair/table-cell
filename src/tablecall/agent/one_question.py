"""Ends the agent's turn at its first question, so that the caller can answer.

A language model can run on: it asks for everything at once, waits for nobody, answers itself and
says goodbye. Asking it not to is not enough, so its reply passes through here before it is spoken.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from livekit.agents import llm

# About 25 seconds of speech. A reply without a question stops at the next full sentence.
MAX_LETTERS = 400

_SENTENCE_END = re.compile(r"[.!:]\s+")
_WORD = re.compile(r"\w")
_TAKE_THE_BRANCH = {"note_details", "note_order", "check_tables", "show_menu"}


async def one_question(reply: AsyncGenerator[Any, None]) -> AsyncGenerator[Any, None]:
    held = ""  # What is not spoken yet: a sentence still being written, or a question.
    letters = 0
    tool_called = False
    async with aclosing(reply):
        async for chunk in reply:
            if not isinstance(chunk, llm.ChatChunk) or chunk.delta is None:
                yield chunk
                continue
            delta, words = chunk.delta, ""
            if delta.content and not tool_called:
                held += delta.content
                question = held.find("?") + 1
                if question and _WORD.search(held, question):
                    # It talks on after its question. A tool call from here on is not heard either:
                    # it would be based on an answer that nobody gave.
                    yield _with(chunk, held[:question], keep_tools=False)
                    return
                ends = [end.end() for end in _SENTENCE_END.finditer(held, 0, question or len(held))]
                if ends:
                    words, held = held[: ends[-1]], held[ends[-1] :]
            if delta.tool_calls:
                # The tool's answer decides what to ask, so a question before it is dropped.
                tool_called = True
                words += "" if "?" in held else held
                held = ""
            yield _with(chunk, words)
            letters += len(words)
            if letters > MAX_LETTERS:
                return
    held = held[: held.find("?") + 1] or held
    if _WORD.search(held):
        yield held


async def one_talking_tool(reply: AsyncGenerator[Any, None]) -> AsyncGenerator[Any, None]:
    """Models like to call choose_branch together with the tool that does the work. Both would
    speak, so only the second one stays, with the branch."""
    held: list[llm.ChatChunk] = []
    async with aclosing(reply):
        async for chunk in reply:
            if isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.tool_calls:
                held.append(chunk)
                if chunk.delta.content:
                    yield _with(chunk, chunk.delta.content, keep_tools=False)
            else:
                yield chunk
    if not held:
        return
    calls = [call for chunk in held if chunk.delta for call in chunk.delta.tool_calls]
    chosen = next((call for call in calls if call.name == "choose_branch"), None)
    if chosen and any(call.name in _TAKE_THE_BRANCH for call in calls):
        branch = {"branch": json.loads(chosen.arguments or "{}").get("branch")}
        calls = [
            call.model_copy(update={"arguments": json.dumps(branch | json.loads(call.arguments))})
            if call.name in _TAKE_THE_BRANCH
            else call
            for call in calls
            if call is not chosen
        ]
    delta = llm.ChoiceDelta(role="assistant", tool_calls=calls)
    yield held[-1].model_copy(update={"delta": delta})


def _with(chunk: llm.ChatChunk, words: str, *, keep_tools: bool = True) -> llm.ChatChunk:
    changes: dict[str, Any] = {"content": words or None}
    if not keep_tools:
        changes["tool_calls"] = []
    assert chunk.delta is not None
    return chunk.model_copy(update={"delta": chunk.delta.model_copy(update=changes)})
