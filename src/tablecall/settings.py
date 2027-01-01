"""Settings that change between a laptop and a server. Read from the environment or .env."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
GROQ_URL = "https://api.groq.com/openai/v1"
# In front of a model name, this means: not on this computer, but at Groq.
GROQ = "groq/"
# Free limits count for each model apart, so another model of the same service can still answer.
SPARE_MODELS = {
    "gemini-3.5-flash-lite": "gemini-3.1-flash-lite, gemini-2.5-flash-lite",
    "openai/gpt-oss-120b": "qwen/qwen3.8-27b",
}

# The services that think, in the order in which they are tried.
Service = Literal["main", "openrouter", "fallback"]
SERVICES: tuple[Service, ...] = ("main", "openrouter", "fallback")


@dataclass(frozen=True, slots=True)
class LanguageModel:
    base_url: str
    name: str
    key: SecretStr
    effort: str | None


class Settings(BaseSettings):
    # An empty value in .env means "not set", so the default applies.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True
    )

    database_url: str = "postgresql://tablecall:tablecall@localhost:5432/tablecall"
    restaurant_file: Path = Path("config/restaurant.toml")

    # LiveKit carries the call. These defaults match `livekit-server --dev`.
    livekit_url: str = "ws://localhost:7880"
    # The address a browser uses, when it differs from the one the servers use.
    livekit_public_url: str | None = None
    livekit_api_key: str = "devkey"
    livekit_api_secret: SecretStr = SecretStr("secret")
    agent_name: str = "tablecall"

    # Any OpenAI-compatible service with tool calling.
    llm_base_url: str = GEMINI_URL
    llm_model: str = "gemini-3.5-flash-lite"
    llm_api_key: SecretStr = SecretStr("")
    # "low" for models that think before they answer. Empty for models without this setting.
    llm_reasoning_effort: str | None = None
    # Optional: OpenRouter, one key for many models. It is used when the first service fails or is
    # out of quota. Without a key it is left out.
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_chat_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    # "none" answers at once. A model that cannot answer without thinking first needs "low".
    openrouter_reasoning_effort: str = "none"
    # Optional last service, used when the ones above fail.
    llm_fallback_base_url: str | None = None
    llm_fallback_model: str | None = None
    llm_fallback_api_key: SecretStr = SecretStr("")
    llm_fallback_reasoning_effort: str | None = None
    # More models of the first and the last service, separated by commas. They take over when a
    # limit is used up. Empty: those from SPARE_MODELS. "none": no more models.
    llm_spare_models: str = ""
    llm_fallback_spare_models: str = ""

    # What hears the guest: "tinyasr" or a size of Whisper such as "whisper-base.en", both on this
    # computer, or "groq/whisper-large-v3-turbo", which sends the sound to Groq.
    stt_model: str = "tinyasr"
    # Only for Groq. Empty: the Groq key of a language model above is used.
    stt_api_key: SecretStr = SecretStr("")

    tts_model: Literal["pocket-tts", "kokoro"] = "pocket-tts"
    pocket_tts_url: str = "http://localhost:8001"
    pocket_tts_voice: str = "alba"
    kokoro_url: str = "http://localhost:8880/v1"
    kokoro_voice: str = "af_heart"

    # Limits that protect the free minutes and the server.
    max_call_minutes: float = Field(default=6, gt=0)
    max_calls_per_caller_per_day: int = Field(default=10, ge=1)
    max_calls_per_day: int = Field(default=60, ge=1)
    # Calls from the public web page, counted apart from phone calls. 0 turns them off.
    max_browser_calls_per_day: int = Field(default=60, ge=0)
    max_calls_at_once: int = Field(default=2, ge=1)

    # A number staff answer, such as +94771234567. Empty: the agent takes a message.
    staff_phone: str | None = None
    # Off by default: a transcript is personal data.
    store_transcripts: bool = False

    staff_password: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    # Set to false only for plain http on localhost.
    secure_cookies: bool = True

    @field_validator("database_url")
    @classmethod
    def _plain_database_url(cls, url: str) -> str:
        """Accept the address that Neon shows, although two parts of it do not work here.

        asyncpg does not know channel_binding, and Neon's pooled address has no LISTEN, which
        the staff page needs for its live updates. The direct address is the same without "-pooler".
        """
        parts = urlsplit(url)
        host = parts.netloc
        if (parts.hostname or "").endswith(".neon.tech"):
            host = host.replace("-pooler.", ".")
        query = [pair for pair in parse_qsl(parts.query) if pair[0] != "channel_binding"]
        return urlunsplit(parts._replace(netloc=host, query=urlencode(query)))

    @model_validator(mode="after")
    def _gemini_needs_only_a_key(self) -> Settings:
        if self.llm_model.startswith("gemini-"):
            self.llm_reasoning_effort = self.llm_reasoning_effort or "low"
        if (self.llm_fallback_model or "").startswith("gemini-"):
            self.llm_fallback_base_url = self.llm_fallback_base_url or GEMINI_URL
            self.llm_fallback_reasoning_effort = self.llm_fallback_reasoning_effort or "low"
        return self

    @field_validator("stt_model")
    @classmethod
    def _is_a_known_kind(cls, model: str) -> str:
        if model != "tinyasr" and not model.startswith(("whisper-", GROQ)):
            raise ValueError(
                "STT_MODEL must be tinyasr, whisper-base.en or groq/whisper-large-v3-turbo"
            )
        return model

    def service(self, which: Service) -> list[LanguageModel]:
        """The models of one service: the one from .env, then its spare ones. Or nothing."""
        url, name, key, effort, spares = {
            "main": (
                self.llm_base_url,
                self.llm_model,
                self.llm_api_key,
                self.llm_reasoning_effort,
                self.llm_spare_models,
            ),
            "openrouter": (
                OPENROUTER_URL if self.openrouter_api_key.get_secret_value() else None,
                self.openrouter_chat_model,
                self.openrouter_api_key,
                self.openrouter_reasoning_effort,
                "none",
            ),
            "fallback": (
                self.llm_fallback_base_url,
                self.llm_fallback_model,
                self.llm_fallback_api_key,
                self.llm_fallback_reasoning_effort,
                self.llm_fallback_spare_models,
            ),
        }[which]
        if not (url and name):
            return []
        models = [LanguageModel(url, name, key, effort)]
        for spare in (spares or SPARE_MODELS.get(name, "")).split(","):
            if (spare := spare.strip()) and spare != "none":
                # Qwen knows no "low", and it is quick without thinking first.
                own = "none" if "qwen" in spare else effort
                models.append(LanguageModel(url, spare, key, own))
        return models

    def language_models(self) -> list[LanguageModel]:
        """Every model that may answer, in the order in which they are tried."""
        return [model for which in SERVICES for model in self.service(which)]

    def groq_key(self) -> str:
        """The key for speech recognition at Groq, or an empty text."""
        candidates = [(GROQ_URL, self.stt_api_key)]
        candidates.append((self.llm_base_url, self.llm_api_key))
        candidates.append((self.llm_fallback_base_url or "", self.llm_fallback_api_key))
        keys = [key.get_secret_value() for url, key in candidates if "api.groq.com" in url]
        return next((key for key in keys if key), "")

    @field_validator("llm_base_url", "llm_fallback_base_url")
    @classmethod
    def _is_an_address(cls, url: str | None, info: ValidationInfo) -> str | None:
        # The value is left out of the message, because it may be a key on the wrong line.
        if url and not url.startswith(("http://", "https://")):
            raise ValueError(
                f"{(info.field_name or '').upper()} must be a web address that starts with https://"
            )
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
