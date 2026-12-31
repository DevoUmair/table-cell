"""`tablecall check` tests your keys, `tablecall api` runs the web API, and `tablecall agent ...`
runs the phone agent."""

from __future__ import annotations

import argparse
import asyncio
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="tablecall", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="run the web API for the staff page")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("check", help="test every key and service in .env")
    commands.add_parser(
        "agent",
        help="run the phone agent: `agent dev`, `agent start` or `agent download-files`",
        add_help=False,
    )
    arguments, rest = parser.parse_known_args()

    if arguments.command != "agent" and rest:
        parser.error(f"unknown arguments: {' '.join(rest)}")
    if arguments.command == "check":
        from .check import run

        sys.exit(0 if asyncio.run(run()) else 1)
    elif arguments.command == "api":
        import uvicorn

        uvicorn.run(
            "tablecall.api.app:create_app",
            factory=True,
            host=arguments.host,
            port=arguments.port,
            # Open live-update streams must not hold up a restart.
            timeout_graceful_shutdown=3,
        )
    else:
        from livekit.agents import cli

        from .agent.worker import prepare_database, server

        if rest and rest[0] in ("dev", "start"):
            asyncio.run(prepare_database())
        sys.argv = ["tablecall agent", *rest]
        cli.run_app(server)


if __name__ == "__main__":
    main()
