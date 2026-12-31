"""Write .env from .env.example with random secrets. It never replaces a .env you have."""

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    target = ROOT / ".env"
    if target.exists():
        sys.exit(".env exists already, so nothing was changed.")
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name, value in {
        "STAFF_PASSWORD": secrets.token_urlsafe(12),
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
    }.items():
        text = text.replace(f"\n{name}=\n", f"\n{name}={value}\n")
    target.write_text(text, encoding="utf-8")
    print("Wrote .env. Now add the LiveKit and LLM keys. The staff password is in the file.")


if __name__ == "__main__":
    main()
