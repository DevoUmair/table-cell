"""A stand-in for the language model that plays back a fixed script.

These tests check what the code does with the model's choices, also with bad ones. They need no
key and give the same result every time. `evals/` checks a real model.
"""

from __future__ import annotations

import json
from collections import deque

from livekit.agents import DEFAULT_API_CONNECT_OPTIONS, llm


class Call:
    def __init__(self, name: str, **arguments: object) -> None:
        self.name, self.arguments = name, arguments


class RunOn:
    """One reply that does several things: it talks, calls tools, and talks on."""

    def __init__(self, *parts: str | Call) -> None:
        self.parts = parts


class ScriptedLLM(llm.LLM):
    """Each entry answers one request: a string to say, a tool to call, a RunOn, or an error."""

    def __init__(self) -> None:
        super().__init__()
        self.script: deque[str | Call | RunOn | Exception] = deque()
        # What the model was given for each answer.
        self.contexts: list[llm.ChatContext] = []

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **_):
        self.contexts.append(chat_ctx.copy())
        return _Stream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class _Stream(llm.LLMStream):
    async def _run(self) -> None:
        step = self._llm.script.popleft()
        if isinstance(step, Exception):
            raise step
        for part in step.parts if isinstance(step, RunOn) else [step]:
            if isinstance(part, str):
                delta = llm.ChoiceDelta(role="assistant", content=part)
            else:
                call = llm.FunctionToolCall(
                    name=part.name,
                    arguments=json.dumps(part.arguments),
                    call_id=f"call_{id(part)}",
                )
                delta = llm.ChoiceDelta(role="assistant", tool_calls=[call])
            self._event_ch.send_nowait(llm.ChatChunk(id="scripted", delta=delta))
