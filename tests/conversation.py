"""A call in text: the guest's words go in, and what the agent says comes out."""

from __future__ import annotations

import asyncio

from livekit.agents import AgentSession

from tablecall.agent.state import CallState

from .scripted_llm import Call, RunOn, ScriptedLLM

CALLER = "+94771234567"


class Conversation:
    def __init__(self, session: AgentSession, model: ScriptedLLM, state: CallState) -> None:
        self.session, self.model, self.state = session, model, state
        self.heard = ""  # What the agent said after the guest's last words.
        self.closed = asyncio.Event()
        session.on("close", lambda _event: self.closed.set())

    @property
    def hung_up(self) -> bool:
        return self.closed.is_set()

    async def guest(self, words: str, *script: str | Call | RunOn) -> list[str]:
        """Say something, let the model follow its script, and return what the tools said."""
        self.model.script.extend(script)
        result = await self.session.run(user_input=words)
        assert not self.model.script, "the agent did not use the whole script"
        self.heard = " | ".join(
            event.item.text_content or ""
            for event in result.events
            if event.type == "message" and event.item.role == "assistant"
        )
        return [
            event.item.output for event in result.events if event.type == "function_call_output"
        ]
