"""Times every answer of a call. LiveKit measures the parts, and this puts them together."""

from __future__ import annotations

from livekit.agents import AgentSession, AgentStateChangedEvent, ConversationItemAddedEvent, llm
from livekit.agents.metrics import LLMMetrics, STTMetrics, TTSMetrics

from ..measure import Source, Turn, now


class Stopwatch:
    """Keeps one `Turn` for each time that the guest spoke and the agent answered."""

    def __init__(
        self,
        session: AgentSession,
        *,
        source: Source,
        stt_model: str,
        tts_model: str,
        call_id: str | None = None,
    ) -> None:
        self.turns: list[Turn] = []
        self._source: Source = source
        self._call_id = call_id
        # As they are written in .env, so that the report shows what to type there.
        self._stt_model, self._tts_model = stt_model, tts_model
        self._open: Turn | None = None
        self._last_word_at: float | None = None
        # The sound is read before LiveKit reports the turn that it belongs to.
        self._reading: list[STTMetrics] = []
        session.on("conversation_item_added", self._on_item)
        session.on("agent_state_changed", self._on_state)
        # LiveKit no longer wants these taken from the session, so they come from the models.
        for model, listener in (
            (session.stt, self._on_stt),
            (session.llm, self._on_llm),
            (session.tts, self._on_tts),
        ):
            if model is not None:
                model.on("metrics_collected", listener)  # type: ignore[union-attr, arg-type]

    def _on_item(self, event: ConversationItemAddedEvent) -> None:
        item = event.item
        if not isinstance(item, llm.ChatMessage) or item.role != "user":
            return
        said = item.metrics
        self._last_word_at = said.get("stopped_speaking_at")
        self._open = Turn(
            source=self._source,
            call_id=self._call_id,
            stt_model=self._stt_model,
            llm_model="",
            tts_model=self._tts_model,
            at=now(),
            words_after=said.get("transcription_delay"),
            turn_after=said.get("end_of_turn_delay"),
        )
        if self._reading:
            self._open.stt_time = sum(one.duration for one in self._reading)
            self._open.stt_sound = sum(one.audio_duration for one in self._reading)
            self._reading = []

    def _on_state(self, event: AgentStateChangedEvent) -> None:
        turn = self._open
        if event.new_state != "speaking" or turn is None or turn.answer_after is not None:
            return
        if self._last_word_at is not None:
            turn.answer_after = event.created_at - self._last_word_at
        self.turns.append(turn)

    def _on_stt(self, metrics: STTMetrics) -> None:
        # A streaming model reports how much it heard, but not how long it worked.
        if metrics.duration > 0:
            self._reading.append(metrics)

    def _on_llm(self, metrics: LLMMetrics) -> None:
        turn = self._open
        if turn is None or metrics.ttft < 0:
            return
        # A later request no longer keeps the guest waiting. The first one can still be reported
        # late, because a long answer is spoken while the model goes on writing.
        if turn.answer_after is not None and turn.ttft is not None:
            return
        if turn.ttft is None:
            turn.ttft = metrics.ttft
        # The model that really answered, which can be the second one.
        turn.llm_model = (metrics.metadata and metrics.metadata.model_name) or metrics.label
        turn.llm_time = (turn.llm_time or 0) + metrics.duration
        turn.tokens_in = (turn.tokens_in or 0) + metrics.prompt_tokens
        turn.tokens_out = (turn.tokens_out or 0) + metrics.completion_tokens

    def _on_tts(self, metrics: TTSMetrics) -> None:
        turn = self._open
        # The first sentence decides how soon the guest hears something.
        if turn is None or turn.ttfa is not None or metrics.cancelled or metrics.ttfb < 0:
            return
        turn.ttfa = metrics.ttfb
        turn.tts_time = metrics.duration
        turn.tts_sound = metrics.audio_duration
