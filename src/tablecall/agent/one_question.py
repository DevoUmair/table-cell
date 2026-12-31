"""Ends the agent's turn at its first question, so that the caller can answer.

A language model can run on: it asks for everything at once, waits for nobody, answers itself and
says goodbye. Asking it not to is not enough, so its reply passes through here before it is spoken.
"""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from livekit.agents import llm

# About 25 seconds of speech. A reply without a question stops at the next full sentence.
MAX_LETTERS = 400

_SENTENCE_END = re.compile(r"[.!:]\s+")
_WORD = re.compile(r"\w")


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


def _with(chunk: llm.ChatChunk, words: str, *, keep_tools: bool = True) -> llm.ChatChunk:
    changes: dict[str, Any] = {"content": words or None}
    if not keep_tools:
        changes["tool_calls"] = []
    assert chunk.delta is not None
    return chunk.model_copy(update={"delta": chunk.delta.model_copy(update=changes)})
