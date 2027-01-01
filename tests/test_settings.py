import pytest
from pydantic import ValidationError

from tablecall.settings import GEMINI_URL, GROQ_URL, OPENROUTER_URL, Settings


def test_the_address_that_neon_shows_is_accepted():
    shown = "postgresql://me:p%40ss@ep-a-1-pooler.eu.aws.neon.tech/db?sslmode=require&channel_binding=require"
    settings = Settings(_env_file=None, database_url=shown)
    assert (
        settings.database_url == "postgresql://me:p%40ss@ep-a-1.eu.aws.neon.tech/db?sslmode=require"
    )


def test_a_key_on_the_wrong_line_is_refused_and_not_shown():
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, llm_fallback_base_url="my-secret-key")
    assert "LLM_FALLBACK_BASE_URL must be a web address" in str(error.value)
    assert "my-secret-key" not in str(error.value)


def test_gemini_is_the_first_choice_and_needs_only_a_key():
    settings = Settings(_env_file=None, llm_reasoning_effort=None)
    assert settings.llm_base_url == GEMINI_URL and settings.llm_model.startswith("gemini-")
    assert settings.llm_reasoning_effort == "low"
    assert settings.llm_fallback_model is None


def test_gemini_as_the_second_model_needs_only_a_model_and_a_key():
    settings = Settings(
        _env_file=None,
        llm_fallback_base_url="",
        llm_fallback_model="gemini-3.5-flash-lite",
        llm_fallback_reasoning_effort=None,
    )
    assert settings.llm_fallback_base_url == GEMINI_URL
    assert settings.llm_fallback_reasoning_effort == "low"


def test_spare_models_of_the_same_service_take_over():
    second = {"llm_fallback_base_url": GROQ_URL, "llm_fallback_model": "openai/gpt-oss-120b"}

    def names(**changes) -> list[str]:
        settings = Settings(_env_file=None, llm_api_key="key", **changes)
        return [one.name for one in settings.language_models()]

    assert names(**second) == [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
    ]
    assert names(llm_spare_models="none") == ["gemini-3.5-flash-lite"]
    assert names(llm_model="mine", llm_spare_models="a, b") == ["mine", "a", "b"]
    *_, last = Settings(_env_file=None, llm_fallback_api_key="k", **second).language_models()
    assert (last.base_url, last.key.get_secret_value(), last.effort) == (GROQ_URL, "k", "none")


def test_openrouter_comes_between_gemini_and_groq():
    groq = {"llm_fallback_base_url": GROQ_URL, "llm_fallback_model": "openai/gpt-oss-120b"}
    settings = Settings(_env_file=None, openrouter_api_key="key", **groq)
    chain = settings.language_models()
    assert [one.base_url for one in chain] == [
        *[GEMINI_URL] * 3,
        OPENROUTER_URL,
        *[GROQ_URL] * 2,
    ]
    assert (chain[3].name, chain[3].effort) == ("nvidia/nemotron-3-ultra-550b-a55b:free", "none")
    # Without a key it is left out.
    assert Settings(_env_file=None, openrouter_chat_model="a/b").service("openrouter") == []


@pytest.mark.parametrize("name", ["tinyasr", "whisper-tiny.en", "groq/whisper-large-v3-turbo"])
def test_the_speech_model_is_chosen_by_name(name):
    assert Settings(_env_file=None, stt_model=name).stt_model == name


def test_a_misspelled_model_is_refused_with_the_right_names():
    with pytest.raises(ValidationError, match=r"whisper-base\.en"):
        Settings(_env_file=None, stt_model="wisper")
    with pytest.raises(ValidationError, match="kokoro"):
        Settings(_env_file=None, tts_model="pocket")


def test_groq_speech_uses_the_key_that_is_already_there():
    def key(**changes) -> str:
        return Settings(_env_file=None, **changes).groq_key()

    second = {"llm_fallback_base_url": GROQ_URL, "llm_fallback_api_key": "second"}
    assert key() == ""
    # A Gemini key does not open Groq.
    assert key(llm_api_key="gemini") == ""
    assert key(llm_api_key="gemini", **second) == "second"
    assert key(llm_base_url=GROQ_URL, llm_api_key="first", **second) == "first"
    assert key(stt_api_key="own", **second) == "own"
