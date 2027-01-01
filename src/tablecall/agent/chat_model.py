"""Lets two different language model services share one conversation."""

from __future__ import annotations

from typing import Any

from livekit.agents import llm
from livekit.plugins import openai

# Gemini signs its own tool calls and refuses a turn with an unsigned one. This is the value that
# Google documents for calls that another model made:
# https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures
_NOT_FROM_GEMINI = {"google": {"thought_signature": "skip_thought_signature_validator"}}


class ChatModel(openai.LLM):
    """An OpenAI-compatible model that can take over in the middle of a call."""

    def __init__(self, *, base_url: str, **options: Any) -> None:
        self.is_gemini = "generativelanguage.googleapis.com" in base_url
        super().__init__(base_url=base_url, **options)
        # The log names a model that fails by its label.
        self._label = self.model

    def chat(  # type: ignore[override]
        self, *, chat_ctx: llm.ChatContext, **options: Any
    ) -> llm.LLMStream:
        items = [self._translate(item) for item in chat_ctx.items]
        return super().chat(chat_ctx=llm.ChatContext(items), **options)

    def _translate(self, item: llm.ChatItem) -> llm.ChatItem:
        if item.type not in ("message", "function_call"):
            return item
        extra = dict(item.extra)
        if not self.is_gemini:
            extra.pop("google", None)
        elif item.type == "function_call" and not extra.get("google"):
            extra |= _NOT_FROM_GEMINI
        return item if extra == item.extra else item.model_copy(update={"extra": extra})
