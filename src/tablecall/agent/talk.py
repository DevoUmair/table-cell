"""What all tools share: speaking fixed words, and reading the caller's last answer."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from typing import Any

from livekit.agents import RunContext, ToolError, llm
from livekit.agents.beta.tools import EndCallTool

from ..calls import Outcome
from ..restaurant import Branch, Restaurant, RuleError, either
from ..speech import say_date, say_time
from .booking_flow import QUESTIONS, in_words
from .state import BRANCHES, CallState, PendingAction

CALL_GOES_ON = "The call goes on. The caller has not said goodbye."
ANYTHING_ELSE = "Is there anything else I can help you with?"

_GOODBYE = re.compile(r"\b(good[ -]?bye|bye|hang up|forget it|never ?mind)\b", re.IGNORECASE)
# These can also answer "any allergies?", so they end a call only when nothing is open.
_FINISHED = re.compile(
    r"\b(that('?s| is) (all|it)|nothing else|no,? thank(s| you)|i('?m| am) (done|finished))\b",
    re.IGNORECASE,
)
# "No, that's right" agrees, and "yes, no problem" does too. "No, seven" and "not right" do not.
_REFUSED = re.compile(
    r"^\W*(no|nope|nah|wait|stop|hold on)\b"
    r"|\b(not|isn't) (quite )?(right|correct|yet|sure)\b"
    r"|\b(wrong|incorrect)\b|\bdon't (book|order|save|change|cancel|do|know)\b",
    re.IGNORECASE,
)
_AGREED = re.compile(
    r"(?<!not )(?<!isn't )(?<!quite )"
    r"\b(yes|yeah|yep|yup|sure|ok|okay|right|correct|fine|good|perfect|go ahead)\b",
    re.IGNORECASE,
)
# A no without a hint of what is wrong, such as "no, that's not right".
_ONLY_NO = re.compile(
    r"^\W*(\b(no|nope|nah|wait|stop|hold on|sorry|that|that's|it|it's|is|isn't|not|quite|wrong"
    r"|right|correct|incorrect)\b\W*)+$",
    re.IGNORECASE,
)


class CarefulEndCall(EndCallTool):
    """Hangs up only when the caller is finished. The model alone cannot decide that."""

    async def _end_call(self, ctx: RunContext[CallState]) -> Any | None:
        state, turn = ctx.userdata, turns(ctx)
        words, unfinished = last_words(ctx), state.unfinished
        finished = _GOODBYE.search(words) or (not unfinished and _FINISHED.search(words))
        # Or the caller has just answered the question below, and the model still wants to end.
        if not finished and state.asked_to_finish_at_turn != turn - 1:
            state.asked_to_finish_at_turn = turn
            question = (
                f"Would you like to go on with the {unfinished}, or stop here?"
                if unfinished
                else ANYTHING_ELSE
            )
            return say(ctx, question, CALL_GOES_ON)
        return await super()._end_call(ctx)


# Speaking


def say(
    ctx: RunContext[CallState], words: str, note: str, *, allow_interruptions: bool = True
) -> llm.ToolResult:
    """Speak fixed words. The model reads the note, but it does not reply until the guest has."""
    ctx.session.say(words, allow_interruptions=allow_interruptions)
    return llm.ToolResult(note, reply_required=False)


def join(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def when(moment: datetime) -> str:
    return f"{say_date(moment.date())} at {say_time(moment)}"


def at_branch(restaurant: Restaurant, branch_id: str) -> str:
    """ " at our Kandy branch", or nothing when there is only one."""
    if not (restaurant.many_branches and branch_id):
        return ""
    return f" at our {restaurant.branch_name(branch_id)} branch"


def branch_names(restaurant: Restaurant) -> str:
    return either([branch.name for branch in restaurant.branches])


def ask_branch(ctx: RunContext[CallState], then: str) -> llm.ToolResult:
    """Nothing about food or tables is said before the caller has chosen a branch."""
    state = ctx.userdata
    state.show = BRANCHES
    return say(
        ctx,
        QUESTIONS["branch"].format(branches=branch_names(state.bookings.restaurant)),
        f"The caller was asked for the branch. When they name one, call {then}.",
    )


class speakable:
    """Turns a broken rule into words that the model can pass on."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind: object, error: BaseException | None, _trace: object) -> None:
        if isinstance(error, RuleError):
            raise ToolError(in_words(error)) from error


# Listening


def turns(ctx: RunContext[CallState]) -> int:
    """How many times the guest has spoken so far."""
    return sum(
        1 for item in ctx.session.history.items if item.type == "message" and item.role == "user"
    )


def last_words(ctx: RunContext[CallState]) -> str:
    for item in reversed(ctx.session.history.items):
        if item.type == "message" and item.role == "user":
            return (item.text_content or "").replace("\u2019", "'")
    return ""


def refused(words: str) -> bool:
    return bool(_REFUSED.search(words)) and not _AGREED.search(words)


def only_said_no(ctx: RunContext[CallState]) -> bool:
    """The caller turned down what was read back, but not what is wrong with it."""
    pending, words = ctx.userdata.pending, last_words(ctx)
    if pending is None or not pending.correct_with or turns(ctx) <= pending.prepared_at_turn:
        return False
    return refused(words) and bool(_ONLY_NO.match(words))


def ask_what_is_wrong(ctx: RunContext[CallState]) -> llm.ToolResult:
    pending = ctx.userdata.pending
    tool = pending.correct_with if pending else "the same tool"
    return say(
        ctx,
        "Sorry about that. What should I change?",
        f"NOT saved, and nothing changed. When the caller says what is wrong, call {tool}.",
    )


# Preparing


def prepare(
    ctx: RunContext[CallState],
    summary: str,
    outcome: Outcome,
    run: Callable[[], Awaitable[str]],
    *,
    correct_with: str = "",
    when_refused: Callable[[RuleError], Awaitable[llm.ToolResult]] | None = None,
) -> str:
    """Get something ready for `confirm`. This saves nothing."""
    state = ctx.userdata

    async def run_and_note() -> str:
        words = await run()
        state.outcome = outcome
        return words

    state.pending = PendingAction(
        summary, outcome, run_and_note, turns(ctx), correct_with, when_refused
    )
    return f"Ready, but NOT saved. Read this back and ask if it is right: {summary}."


# Reading what the model wrote


def has_digits(phone: str | None) -> bool:
    """Models sometimes send words such as "known number" instead of leaving the phone out."""
    return any(character.isdigit() for character in phone or "")


def only_digits(code: str) -> str:
    return "".join(character for character in code if character.isdigit())


def named_branch(restaurant: Restaurant, words: str) -> Branch:
    branch = restaurant.find_branch(words)
    if branch is None:
        raise ToolError(f"We have no branch there. Our branches: {branch_names(restaurant)}.")
    return branch


def parse_day(day: str) -> date:
    try:
        return date.fromisoformat(day.strip())
    except ValueError:
        raise ToolError("Give the date as YYYY-MM-DD.") from None


def parse_time(at: str) -> time:
    try:
        clock = time.fromisoformat(at.strip())
    except ValueError:
        raise ToolError("Give the time as HH:MM, on a 24-hour clock.") from None
    if clock.tzinfo is not None:
        raise ToolError("Give the time as HH:MM, on a 24-hour clock.")
    return clock
