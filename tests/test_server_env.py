"""The .env that the deployment writes on the server from the values on GitHub."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from dotenv import dotenv_values

from .conftest import ROOT

SECRETS = {
    "LIVEKIT_URL": "wss://demo.livekit.cloud",
    "LIVEKIT_API_KEY": "key",
    "LIVEKIT_API_SECRET": "a$b#c d",
    "LLM_API_KEY": "gemini",
    "STAFF_PASSWORD": 'say "hello" $HOME',
    "SESSION_SECRET": "s" * 32,
    "POSTGRES_PASSWORD": "abc-DEF_123",
    "SITE_ADDRESS": "https://book.example.com/",
}


def run(secrets: dict[str, str], **variables: str) -> subprocess.CompletedProcess[str]:
    # GitHub passes a secret that does not exist as an empty text.
    environment = {"STAFF_PHONE": "", **secrets, "VARIABLES": json.dumps(variables)}
    script = str(ROOT / "deploy" / "aws" / "server_env.py")
    return subprocess.run(
        [sys.executable, "-I", script], env=environment, capture_output=True, text=True
    )


def test_secrets_and_variables_replace_the_lines_of_the_example(tmp_path):
    result = run(SECRETS, STT_MODEL="whisper-base.en", LIVEKIT_PUBLIC_URL="wss://other")
    assert result.returncode == 0, result.stderr
    file = tmp_path / ".env"
    file.write_text(result.stdout, encoding="utf-8")
    values = dotenv_values(file, interpolate=False)
    example = dotenv_values(ROOT / ".env.example", interpolate=False)

    assert values == {
        **example,
        **SECRETS,
        "SITE_ADDRESS": "book.example.com",
        "SECURE_COOKIES": "true",
        "STT_MODEL": "whisper-base.en",
        "LIVEKIT_PUBLIC_URL": "wss://other",
    }
    assert result.stdout.count("\nSTT_MODEL=") == 1


def test_plain_http_turns_secure_cookies_off():
    assert "\nSECURE_COOKIES='false'\n" in run({**SECRETS, "SITE_ADDRESS": ":80"}).stdout


@pytest.mark.parametrize(
    ("name", "value", "problem"),
    [
        ("LLM_API_KEY", "", "LLM_API_KEY is missing"),
        ("LIVEKIT_URL", "https://demo.livekit.cloud", "LIVEKIT_URL must start with wss://"),
        ("SESSION_SECRET", "secret-17", "SESSION_SECRET needs 32 characters or more"),
        ("POSTGRES_PASSWORD", "secret@17", "POSTGRES_PASSWORD may only have letters"),
        ("STAFF_PASSWORD", "secret'17", "STAFF_PASSWORD must be one line"),
    ],
)
def test_a_wrong_secret_is_named_and_not_shown(name, value, problem):
    result = run({**SECRETS, name: value})
    assert result.returncode == 1
    assert result.stdout == ""
    assert f"::error::Environment production on GitHub: {problem}" in result.stderr
    assert "secret" not in result.stderr
