import pytest
from pydantic import ValidationError

from tablecall.settings import GEMINI_URL, Settings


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
