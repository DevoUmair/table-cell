"""Print the .env of the server: .env.example, filled in with the values that are stored on GitHub.

The deployment runs this (.github/workflows/ci-cd.yml). Each secret arrives as an environment
variable with its own name. All GitHub variables arrive together, as JSON, in VARIABLES.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"
NEEDED = (
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "LLM_API_KEY",
    "STAFF_PASSWORD",
    "SESSION_SECRET",
    "POSTGRES_PASSWORD",
    "SITE_ADDRESS",
)
OPTIONAL = ("OPENROUTER_API_KEY", "LLM_FALLBACK_API_KEY", "STT_API_KEY", "STAFF_PHONE")


def collect(secrets: Mapping[str, str], variables: Mapping[str, str]) -> dict[str, str]:
    """Every setting that has a value. A secret wins over a variable with the same name."""
    given = {name: secrets[name] for name in NEEDED + OPTIONAL if secrets.get(name)}
    found = {name: value.strip() for name, value in {**variables, **given}.items() if value.strip()}
    if site := found.get("SITE_ADDRESS"):
        found["SITE_ADDRESS"] = site = site.removeprefix("https://").rstrip("/")
        # Without HTTPS, a browser does not send a secure cookie, and the staff sign-in fails.
        found.setdefault("SECURE_COOKIES", str(not site.startswith((":", "http://"))).lower())
    return found


def problems(found: Mapping[str, str]) -> list[str]:
    """What the owner has to put right on GitHub. It never repeats a value."""
    wrong = [f"{name} is missing" for name in NEEDED if name not in found]
    wrong += [
        f"{name} must be one line without the character '"
        for name, value in found.items()
        if "'" in value or "\n" in value
    ]
    if not re.match(r"wss?://", found.get("LIVEKIT_URL", "wss://")):
        wrong.append("LIVEKIT_URL must start with wss://")
    if len(found.get("SESSION_SECRET", "x" * 32)) < 32:
        wrong.append("SESSION_SECRET needs 32 characters or more")
    # It becomes a part of the database address, where other characters have a meaning.
    if not re.fullmatch(r"[\w.-]+", found.get("POSTGRES_PASSWORD", "x"), re.ASCII):
        wrong.append("POSTGRES_PASSWORD may only have letters, numbers and the characters - _ .")
    return wrong


def fill_in(example: str, found: Mapping[str, str]) -> str:
    # In single quotes, Docker Compose takes a value as it is, also one with $ or #.
    left = {name: f"{name}='{value}'" for name, value in found.items()}
    lines = [left.pop(line.partition("=")[0], line) for line in example.splitlines()]
    return "\n".join([*lines, *left.values()]) + "\n"


def main() -> None:
    found = collect(os.environ, json.loads(os.environ.get("VARIABLES") or "{}"))
    if wrong := problems(found):
        for problem in wrong:
            print(f"::error::Environment production on GitHub: {problem}", file=sys.stderr)
        sys.exit(1)
    print(fill_in(EXAMPLE.read_text(encoding="utf-8"), found), end="")


if __name__ == "__main__":
    main()
