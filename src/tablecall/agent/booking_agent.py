"""The agent's tools. The model picks a tool, and this code decides what really happens."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterable, Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import date, datetime, time
from typing import Any

import asyncpg
from livekit.agents import Agent, ModelSettings, RunContext, ToolError, function_tool, llm
from livekit.agents.beta.tools import EndCallTool

from ..bookings import MAX_NAME, Booking, BookingError, NoTableError, normalise_phone
from ..calls import Outcome
from ..speech import say_code, say_date, say_party, say_phone, say_time
from .booking_flow import QUESTIONS, BookingDraft, answer, in_words, statements, take_back
from .one_question import one_question
from .prompt import greeting, instructions
from .state import CallState, PendingAction

logger = logging.getLogger("tablecall.agent")

MAX_WRONG_CODES = 3
CALL_GOES_ON = "The call goes on. The caller has not said goodbye."
ANYTHING_ELSE = "Is there anything else I can help you with?"

_GOODBYE = re.compile(r"\b(good[ -]?bye|bye|hang up|forget it|never ?mind)\b", re.IGNORECASE)
# These can also answer "any allergies?", so they end a call only when no booking is open.
_FINISHED = re.compile(
    r"\b(that('?s| is) (all|it)|nothing else|no,? thank(s| you)|i('?m| am) (done|finished))\b",
    re.IGNORECASE,
)
# "No, that's right" agrees, and "yes, no problem" does too. "No, seven" and "not right" do not.
_REFUSED = re.compile(
    r"^\W*(no|nope|nah|wait|stop|hold on)\b"
    r"|\b(not|isn't) (quite )?(right|correct|yet|sure)\b"
    r"|\b(wrong|incorrect)\b|\bdon't (book|save|change|cancel|do|know)\b",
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
_DATABASE_DOWN = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)


class CarefulEndCall(EndCallTool):
    """Hangs up only when the caller is finished. The model alone cannot decide that."""

    async def _end_call(self, ctx: RunContext[CallState]) -> Any | None:
        state, turn = ctx.userdata, _turns(ctx)
        words = _last_words(ctx)
        booking_open = state.draft is not None or state.pending is not None
        finished = _GOODBYE.search(words) or (not booking_open and _FINISHED.search(words))
        # Or the caller has just answered the question below, and the model still wants to end.
        if not finished and state.asked_to_finish_at_turn != turn - 1:
            state.asked_to_finish_at_turn = turn
            question = (
                "Would you like to go on with the booking, or stop here?"
                if booking_open
                else ANYTHING_ELSE
            )
            return _say(ctx, question, CALL_GOES_ON)
        return await super()._end_call(ctx)


class BookingAgent(Agent):
    def __init__(self, state: CallState) -> None:
        restaurant = state.bookings.restaurant
        tools: list = [
            CarefulEndCall(
                end_instructions="Thank the caller and say goodbye in one short sentence.",
                ignore_on_enter=True,
            )
        ]
        if state.transfer is not None:
            tools.append(transfer_to_staff)
        super().__init__(
            instructions=instructions(
                restaurant,
                restaurant.now(),
                caller_phone=state.caller_phone,
                caller_bookings=[_with_code(booking) for booking in state.allowed.values()],
                can_transfer=state.transfer is not None,
            ),
            tools=tools,
        )

    async def on_enter(self) -> None:
        # Fixed words: the first sound comes sooner, and the caller always hears that it is an AI.
        state: CallState = self.session.userdata
        self.session.say(greeting(state.bookings.restaurant))

    def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterable[Any]:
        return one_question(Agent.default.llm_node(self, chat_ctx, tools, model_settings))

    # Looking

    @function_tool
    async def check_tables(
        self, ctx: RunContext[CallState], day: str, party_size: int, at: str | None = None
    ) -> str:
        """Check which times are free, when the caller asks before they have decided.

        Args:
            day: The date as YYYY-MM-DD.
            party_size: How many people, children included.
            at: A 24-hour time as HH:MM, if the caller named one.
        """
        service = ctx.userdata.bookings
        if at is not None:
            starts_at = _moment(ctx, day, at)
            with _speakable():
                await service.check_available(starts_at, party_size)
            return f"A table for {say_party(party_size)} is free on {_when(starts_at)}."
        wanted = _parse_day(day)
        if party_size > service.restaurant.largest_table:
            raise ToolError(f"Our largest table seats {service.restaurant.largest_table}.")
        free = await service.free_slots(wanted, party_size)
        if not free:
            closed = service.restaurant.opening(wanted) is None
            raise ToolError(
                f"The restaurant is {'closed' if closed else 'full'} on {say_date(wanted)}."
            )
        return (
            f"Free on {say_date(wanted)} for {say_party(party_size)}: {_ranges(ctx, free)}. "
            "Do not read all of these out. Ask what time suits them."
        )

    # Preparing. Nothing below is saved until `confirm`.

    @function_tool
    async def note_details(
        self,
        ctx: RunContext[CallState],
        day: str | None = None,
        at: str | None = None,
        party_size: int | None = None,
        guest_name: str | None = None,
        phone: str | None = None,
        notes: str | None = None,
        side_answer: str | None = None,
    ) -> llm.ToolResult:
        """Write down what the caller said about a new booking. Call this as soon as they want a
        table, and again after each answer or correction. It then speaks to the caller itself: it
        asks the next question, or reads the booking back. So say nothing in the same turn.
        Leave out every detail that the caller has not said.

        Args:
            day: The date as YYYY-MM-DD.
            at: The 24-hour time as HH:MM.
            party_size: How many people, children included.
            guest_name: The name for the booking.
            phone: The phone number, only if the caller said one.
            notes: Allergies or requests such as a high chair. Write "none" if the caller was asked
                and has none.
            side_answer: Only if the caller also asked you something, such as about parking: your
                answer in one short sentence. It is spoken before the next question.
        """
        state = ctx.userdata
        restaurant = state.bookings.restaurant
        if _only_said_no(ctx):
            # Whatever the model wrote down now, the caller did not say it.
            return _ask_what_is_wrong(ctx)
        # Everything is read before anything is kept, so a wrong format changes nothing.
        new_day = _parse_day(day) if day and answer(day) else None
        new_at = _parse_time(at) if at and answer(at) else None
        if party_size:
            with _speakable():
                state.bookings.check_party(party_size)

        # The details may change now, so an earlier "yes" no longer counts.
        state.pending = None
        draft = state.draft = state.draft or BookingDraft(phone=state.caller_phone)
        problems: dict[str, str] = {}
        heard: list[str] = []
        if new_day and new_day != draft.day:
            draft.day = new_day
            heard.append(say_date(new_day))
        if new_at is not None and new_at != draft.at:
            draft.at = new_at
            heard.append(say_time(new_at))
        if party_size and party_size != draft.party_size:
            draft.party_size = party_size
            heard.append(say_party(party_size))
        if name := answer(guest_name):
            draft.guest_name = name[:MAX_NAME]
        if _has_digits(phone):
            draft.phone = normalise_phone(phone, restaurant.phone_region)
            if draft.phone is None:
                problems["phone"] = "Sorry, I did not get the whole number."
        if notes is not None:
            draft.add_notes(notes)
        problems |= await take_back(state.bookings, draft)
        return _next_step(ctx, draft, problems, heard, first=statements(side_answer))

    @function_tool
    async def find_booking(self, ctx: RunContext[CallState], code: str | None = None) -> str:
        """Find the caller's own booking, before changing or cancelling it.

        Args:
            code: The six-digit booking code. Leave it out first: the caller's phone number is
                tried. Ask for the code only if that finds nothing.
        """
        state = ctx.userdata
        found: list[Booking] = []
        if code:
            if state.wrong_codes >= MAX_WRONG_CODES:
                raise ToolError("Too many wrong codes. Offer to take a message for the staff.")
            booking = await state.bookings.upcoming_for_code(code)
            if booking is None:
                state.wrong_codes += 1
                raise ToolError("No upcoming booking has that code. Ask them to repeat it.")
            found = [booking]
        elif state.caller_phone:
            found = await state.bookings.upcoming_for_phone(state.caller_phone)
        if not found:
            raise ToolError("Nothing found for this phone number. Ask for the six-digit code.")
        state.allowed.update({booking.code: booking for booking in found})
        lines = [_with_code(booking) for booking in found]
        return "Found " + "; ".join(lines) + ". Check with the caller which one they mean."

    @function_tool
    async def start_change(
        self, ctx: RunContext[CallState], code: str, day: str, at: str, party_size: int
    ) -> str:
        """Prepare a change to a booking that find_booking has found. This does not save it.

        Args:
            code: The booking code from find_booking.
            day: The new date as YYYY-MM-DD, or the old one if it stays the same.
            at: The new 24-hour time as HH:MM, or the old one if it stays the same.
            party_size: The new number of people, or the old one if it stays the same.
        """
        state = ctx.userdata
        booking = _allowed(ctx, code)
        starts_at = _moment(ctx, day, at)
        with _speakable():
            await state.bookings.check_available(starts_at, party_size, ignore_booking=booking.id)

        async def save() -> str:
            changed = await state.bookings.change(
                booking.id, starts_at=starts_at, party_size=party_size
            )
            state.allowed[changed.code] = changed
            return f"Your booking is changed. It is now for {_describe(changed)}, same code."

        summary = (
            f"move {booking.guest_name}'s booking from {_when(booking.starts_at)} for "
            f"{say_party(booking.party_size)} to {_when(starts_at)} for {say_party(party_size)}"
        )
        return _prepare(ctx, summary, "changed", save)

    @function_tool
    async def start_cancel(self, ctx: RunContext[CallState], code: str) -> str:
        """Prepare to cancel a booking that find_booking has found. This does not cancel it.

        Args:
            code: The booking code from find_booking.
        """
        state = ctx.userdata
        booking = _allowed(ctx, code)

        async def save() -> str:
            await state.bookings.cancel(booking.id)
            state.allowed.pop(booking.code, None)
            return "Your booking is cancelled."

        return _prepare(ctx, f"cancel the booking: {_describe(booking)}", "cancelled", save)

    # Saving

    @function_tool
    async def confirm(self, ctx: RunContext[CallState]) -> llm.ToolResult:
        """Save what was prepared, and tell the caller. Call this only after the details were read
        back and the caller agreed. Say nothing in the same turn.
        """
        state = ctx.userdata
        pending = state.pending
        if pending is None:
            # Say how to recover: a model that skipped the first step otherwise just apologises.
            raise ToolError(
                "Nothing is waiting to be confirmed, so nothing was saved now. If the caller has "
                "just agreed to something new, call note_details, start_change or start_cancel "
                "now with the details they gave."
            )
        # The rule in code: the guest must have spoken since the details were prepared.
        if _turns(ctx) <= pending.prepared_at_turn:
            raise ToolError(
                f"The caller has not answered yet. Ask if this is right: {pending.summary}."
            )
        # And they must not have said no. A model sometimes hears a yes in any answer.
        if _only_said_no(ctx):
            return _ask_what_is_wrong(ctx)
        if _refused(_last_words(ctx)):
            raise ToolError(
                "The caller did not agree, so nothing was saved. If they corrected something, "
                "call note_details or start_change with it. If not, ask what should be different."
            )
        # A caller who talks over this moment must not leave a booking half told.
        ctx.disallow_interruptions()
        state.pending = None
        try:
            words = await pending.run()
        except BookingError as error:
            return await _refused_at_the_end(ctx, pending, error)
        except _DATABASE_DOWN:
            logger.exception("saving failed")
            state.pending = replace(pending, prepared_at_turn=_turns(ctx))
            return _say(
                ctx,
                "Sorry, I could not save that because of a technical problem. Shall I try again?",
                "NOT saved. If the caller agrees, call confirm again.",
            )
        # Fixed words, so the code is always read out digit by digit and never made up.
        return _say(ctx, f"{words} {ANYTHING_ELSE}", "Saved.", allow_interruptions=False)

    # Handing over

    @function_tool
    async def leave_message(
        self,
        ctx: RunContext[CallState],
        guest_name: str,
        message: str,
        phone: str | None = None,
    ) -> str:
        """Write a message for the staff, who will call back.

        Args:
            guest_name: The caller's name.
            message: What they want, in one or two sentences.
            phone: Only if they gave a different number from the one they call from.
        """
        state = ctx.userdata
        region = state.bookings.restaurant.phone_region
        contact = normalise_phone(phone, region) if _has_digits(phone) else state.caller_phone
        if contact is None:
            raise ToolError("Ask for a phone number, so that the staff can call back.")
        await state.log.leave_message(
            call_id=state.call_id, guest_name=guest_name, phone=contact, body=message
        )
        if state.outcome == "no_action":
            state.outcome = "message"
        return "The message is saved. Tell the caller that the staff will call back."


@function_tool
async def transfer_to_staff(ctx: RunContext[CallState]) -> str:
    """Pass the call to a person, when the caller asks for one or you cannot help."""
    state = ctx.userdata
    if state.transfer is None:
        raise ToolError("Nobody can take the call now. Offer to take a message.")
    await ctx.session.say("One moment, I will connect you to our staff.", allow_interruptions=False)
    try:
        await state.transfer()
    except Exception as error:
        raise ToolError("The transfer did not work. Offer to take a message.") from error
    state.outcome = "transferred"
    return "The caller is now with the staff. Say nothing more."


# Helpers


def _has_digits(phone: str | None) -> bool:
    """Models sometimes send words such as "known number" instead of leaving the phone out."""
    return any(character.isdigit() for character in phone or "")


def _with_code(booking: Booking) -> str:
    return f"code {booking.code}: {_describe(booking)}"


class _speakable:
    """Turns a broken booking rule into words that the model can pass on."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind: object, error: BaseException | None, _trace: object) -> None:
        if isinstance(error, BookingError):
            raise ToolError(in_words(error)) from error


def _turns(ctx: RunContext[CallState]) -> int:
    """How many times the guest has spoken so far."""
    return sum(
        1 for item in ctx.session.history.items if item.type == "message" and item.role == "user"
    )


def _last_words(ctx: RunContext[CallState]) -> str:
    for item in reversed(ctx.session.history.items):
        if item.type == "message" and item.role == "user":
            return (item.text_content or "").replace("\u2019", "'")
    return ""


def _refused(words: str) -> bool:
    return bool(_REFUSED.search(words)) and not _AGREED.search(words)


def _only_said_no(ctx: RunContext[CallState]) -> bool:
    """The caller turned down the booking that was read back, but not what is wrong with it."""
    pending, words = ctx.userdata.pending, _last_words(ctx)
    if pending is None or pending.outcome != "booked" or _turns(ctx) <= pending.prepared_at_turn:
        return False
    return _refused(words) and bool(_ONLY_NO.match(words))


def _ask_what_is_wrong(ctx: RunContext[CallState]) -> llm.ToolResult:
    return _say(
        ctx,
        "Sorry about that. What should I change?",
        "NOT saved, and nothing changed. When the caller says what is wrong, call note_details.",
    )


def _say(
    ctx: RunContext[CallState], words: str, note: str, *, allow_interruptions: bool = True
) -> llm.ToolResult:
    """Speak fixed words. The model reads the note, but it does not reply until the guest has."""
    ctx.session.say(words, allow_interruptions=allow_interruptions)
    return llm.ToolResult(note, reply_required=False)


def _prepare(
    ctx: RunContext[CallState], summary: str, outcome: Outcome, run: Callable[[], Awaitable[str]]
) -> str:
    state = ctx.userdata

    async def run_and_note() -> str:
        answer = await run()
        state.outcome = outcome
        return answer

    state.pending = PendingAction(summary, outcome, run_and_note, _turns(ctx))
    return f"Ready, but NOT saved. Read this back and ask if it is right: {summary}."


def _join(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def _next_step(
    ctx: RunContext[CallState],
    draft: BookingDraft,
    problems: dict[str, str],
    heard: Sequence[str] = (),
    first: str = "",
) -> llm.ToolResult:
    """Ask for the next missing detail, or read the whole booking back."""
    warning = note = ""
    own = _own_booking_then(ctx, draft)
    if own and own.code != draft.told_about:
        draft.told_about = own.code
        warning = (
            f"You already have a booking for {say_party(own.party_size)} at "
            f"{say_time(own.starts_at)} that day. This would be another one."
        )
        note = f" If they meant that booking, code {own.code}, use start_change instead."
    missing = draft.next_missing()
    if missing is None:
        summary = _prepare_booking(ctx, draft)
        return _say(
            ctx,
            _join(first, warning, f"Let me read that back: {summary}. Is that right?"),
            f"NOT saved yet. It was read back to the caller. If they agree, call confirm.{note}",
        )
    if missing == "notes":
        draft.notes_asked = True
    # Repeating what was understood lets the caller correct it at once.
    before = problems.get(missing) or (f"{', '.join(heard)}." if heard and not problems else "")
    return _say(
        ctx,
        _join(first, before, warning, QUESTIONS[missing]),
        f"Noted. NOT saved yet. The caller was asked for: {missing}.{note}",
    )


async def _refused_at_the_end(
    ctx: RunContext[CallState], pending: PendingAction, error: BookingError
) -> llm.ToolResult:
    """The caller agreed, but someone else was faster. Say so, and offer the nearest times."""
    state = ctx.userdata
    if pending.outcome == "booked" and state.draft:
        return _next_step(ctx, state.draft, await take_back(state.bookings, state.draft))
    if isinstance(error, NoTableError):
        ask = "Your old booking has not changed. What other time would you like?"
    else:
        ask = ANYTHING_ELSE
    return _say(ctx, f"Sorry. {in_words(error)} {ask}", f"NOT saved. {in_words(error)}")


def _own_booking_then(ctx: RunContext[CallState], draft: BookingDraft) -> Booking | None:
    """A booking of this caller at the same time. Only one that they have shown a right to."""
    if draft.day is None or draft.at is None:
        return None
    service = ctx.userdata.bookings
    starts_at = service.restaurant.moment(draft.day, draft.at)
    return next((b for b in ctx.userdata.allowed.values() if service.overlaps(b, starts_at)), None)


def _prepare_booking(ctx: RunContext[CallState], draft: BookingDraft) -> str:
    """Get a complete booking ready for `confirm`, and return the words that describe it."""
    state = ctx.userdata
    restaurant = state.bookings.restaurant
    day, at, party_size, name = draft.day, draft.at, draft.party_size, draft.guest_name
    phone, notes = draft.phone, draft.notes or ""
    assert day and at is not None and party_size and name
    starts_at = restaurant.moment(day, at)
    tried = False

    async def save() -> str:
        nonlocal tried
        service = state.bookings
        # If the connection broke while saving, the booking may be there. Do not make a second one.
        there = await service.saved_in_call(state.call_id, starts_at) if tried else []
        tried = True
        booking = next((b for b in there if b.code not in state.allowed), None)
        if booking is None:
            booking = await service.create(
                guest_name=name,
                phone=phone,
                party_size=party_size,
                starts_at=starts_at,
                notes=notes + await _for_staff(state, phone, starts_at),
                source=state.channel,
                call_id=state.call_id,
            )
        state.allowed[booking.code] = booking
        state.draft = None
        return f"Your table is booked. Your booking code is {say_code(booking.code)}."

    summary = f"a table for {say_party(party_size)} on {_when(starts_at)}, under the name {name}"
    if phone and phone != state.caller_phone:
        summary += f", phone number {say_phone(phone, restaurant.phone_region)}"
    if notes:
        summary += f", with the note: {notes.rstrip('.')}"
    _prepare(ctx, summary, "booked", save)
    return summary


async def _for_staff(state: CallState, phone: str | None, starts_at: datetime) -> str:
    """A remark if this number has another booking then. The caller only said the number, so
    telling them would tell anyone about someone else's booking.
    """
    if phone is None:
        return ""
    for booking in await state.bookings.upcoming_for_phone(phone):
        if booking.code not in state.allowed and state.bookings.overlaps(booking, starts_at):
            return f" (Same phone number as booking {booking.code})"
    return ""


def _allowed(ctx: RunContext[CallState], code: str) -> Booking:
    digits = "".join(character for character in code if character.isdigit())
    booking = ctx.userdata.allowed.get(digits)
    if booking is None:
        raise ToolError("Use find_booking first.")
    return booking


def _parse_day(day: str) -> date:
    try:
        return date.fromisoformat(day.strip())
    except ValueError:
        raise ToolError("Give the date as YYYY-MM-DD.") from None


def _parse_time(at: str) -> time:
    try:
        clock = time.fromisoformat(at.strip())
    except ValueError:
        raise ToolError("Give the time as HH:MM, on a 24-hour clock.") from None
    if clock.tzinfo is not None:
        raise ToolError("Give the time as HH:MM, on a 24-hour clock.")
    return clock


def _moment(ctx: RunContext[CallState], day: str, at: str) -> datetime:
    return ctx.userdata.bookings.restaurant.moment(_parse_day(day), _parse_time(at))


def _when(moment: datetime) -> str:
    return f"{say_date(moment.date())} at {say_time(moment)}"


def _describe(booking: Booking) -> str:
    return (
        f"{say_party(booking.party_size)} on {_when(booking.starts_at)}, name {booking.guest_name}"
    )


def _ranges(ctx: RunContext[CallState], slots: list[datetime]) -> str:
    """ "12 noon to 2 PM, 7 PM to 9 PM" is shorter than thirty separate times."""
    step = ctx.userdata.bookings.restaurant.booking.slot_minutes * 60
    ranges: list[list[datetime]] = []
    for slot in slots:
        if ranges and (slot - ranges[-1][-1]).total_seconds() == step:
            ranges[-1].append(slot)
        else:
            ranges.append([slot])
    return ", ".join(
        say_time(group[0]) if len(group) == 1 else f"{say_time(group[0])} to {say_time(group[-1])}"
        for group in ranges
    )
