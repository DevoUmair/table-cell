"""The tools for tables. The model picks a tool, and this code decides what really happens."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from livekit.agents import RunContext, ToolError, function_tool, llm

from ..bookings import Booking, NoTableError
from ..customers import MAX_NAME, normalise_phone
from ..restaurant import RuleError
from ..speech import say_code, say_date, say_party, say_phone, say_time
from .booking_flow import QUESTIONS, BookingDraft, answer, in_words, statements, take_back
from .state import BRANCHES, CallState
from .talk import (
    ANYTHING_ELSE,
    ask_branch,
    ask_what_is_wrong,
    at_branch,
    branch_names,
    has_digits,
    join,
    named_branch,
    only_digits,
    only_said_no,
    parse_day,
    parse_time,
    prepare,
    say,
    speakable,
    when,
)
from .ticket import booking_ticket


@function_tool
async def check_tables(
    ctx: RunContext[CallState],
    day: str,
    party_size: int,
    at: str | None = None,
    branch: str | None = None,
) -> str | llm.ToolResult:
    """Check which times are free, when the caller asks before they have decided.

    Args:
        day: The date as YYYY-MM-DD.
        party_size: How many people, children included.
        at: A 24-hour time as HH:MM, if the caller named one.
        branch: The branch that the caller asks about.
    """
    state = ctx.userdata
    service = state.bookings
    restaurant = service.restaurant
    if branch and answer(branch):
        state.settle(named_branch(restaurant, branch).id)
    if state.branch is None:
        return ask_branch(ctx, "check_tables again, with the branch")
    service = service.at(state.branch)
    restaurant = service.restaurant
    where = at_branch(restaurant, restaurant.branch.id)
    if at and answer(at):
        starts_at = restaurant.moment(parse_day(day), parse_time(at))
        with speakable():
            await service.check_available(starts_at, party_size)
        return f"A table for {say_party(party_size)}{where} is free on {when(starts_at)}."
    wanted = parse_day(day)
    if party_size > restaurant.largest_table:
        raise ToolError(f"The largest table{where} seats {restaurant.largest_table}.")
    free = await service.free_slots(wanted, party_size)
    if not free:
        closed = restaurant.opening(wanted) is None
        raise ToolError(
            f"The restaurant{where} is {'closed' if closed else 'full'} on {say_date(wanted)}."
        )
    return (
        f"Free{where} on {say_date(wanted)} for {say_party(party_size)}: "
        f"{_ranges(free, restaurant.booking.slot_minutes)}. "
        "Do not read all of these out. Ask what time suits them."
    )


@function_tool
async def note_details(
    ctx: RunContext[CallState],
    branch: str | None = None,
    day: str | None = None,
    at: str | None = None,
    party_size: int | None = None,
    guest_name: str | None = None,
    phone: str | None = None,
    notes: str | None = None,
    side_answer: str | None = None,
) -> llm.ToolResult:
    """Write down what the caller said about a new table booking. Call this as soon as they want a
    table, and again after each answer or correction. It then speaks to the caller itself: it
    asks the next question, or reads the booking back. So say nothing in the same turn.
    Leave out every detail that the caller has not said.

    Args:
        branch: The branch.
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
    if only_said_no(ctx):
        # Whatever the model wrote down now, the caller did not say it.
        return ask_what_is_wrong(ctx)
    # Everything is read before anything is kept, so a wrong format changes nothing.
    new_day = parse_day(day) if day and answer(day) else None
    new_at = parse_time(at) if at and answer(at) else None
    if party_size and party_size > restaurant.largest_table_anywhere:
        raise ToolError(
            f"Our largest table seats {restaurant.largest_table_anywhere}. "
            "For a bigger group, staff need to call the guest back."
        )

    # The details may change now, so an earlier "yes" no longer counts.
    state.pending = None
    draft = state.draft
    if draft is None:
        draft = state.draft = BookingDraft(branch=state.branch, phone=state.caller_phone)
    problems: dict[str, str] = {}
    heard: list[str] = []
    if said := answer(branch):
        found = restaurant.find_branch(said)
        if found is None:
            problems["branch"] = "Sorry, we have no branch there."
        elif found.id != draft.branch:
            draft.branch = found.id
            heard.append(found.name)
    if new_day and new_day != draft.day:
        draft.day = new_day
        heard.append(say_date(new_day))
    if new_at is not None and new_at != draft.at:
        draft.at = new_at
        heard.append(say_time(new_at))
    if party_size and party_size > 0 and party_size != draft.party_size:
        draft.party_size = party_size
        heard.append(say_party(party_size))
    if name := answer(guest_name):
        draft.guest_name = name[:MAX_NAME]
    if has_digits(phone):
        draft.phone = normalise_phone(phone, restaurant.phone_region)
        if draft.phone is None:
            problems["phone"] = "Sorry, I did not get the whole number."
    if notes is not None:
        draft.add_notes(notes)
    if draft.branch:
        state.settle(draft.branch)
    problems |= await take_back(state.bookings, draft)
    return _next_step(ctx, draft, problems, heard, first=statements(side_answer))


@function_tool
async def start_change(
    ctx: RunContext[CallState], code: str, day: str, at: str, party_size: int
) -> str:
    """Prepare a change to a table booking of the caller, at the same branch. This does not save it.

    Args:
        code: The code of the booking.
        day: The new date as YYYY-MM-DD, or the old one if it stays the same.
        at: The new 24-hour time as HH:MM, or the old one if it stays the same.
        party_size: The new number of people, or the old one if it stays the same.
    """
    state = ctx.userdata
    booking = state.allowed.get(only_digits(code))
    if booking is None:
        raise ToolError("That is not a booking of this caller. Use look_up first.")
    with speakable():
        service = state.bookings.at(booking.branch)
        starts_at = service.restaurant.moment(parse_day(day), parse_time(at))
        await service.check_available(starts_at, party_size, ignore_booking=booking.id)

    async def save() -> str:
        changed = await service.change(booking.id, starts_at=starts_at, party_size=party_size)
        state.allowed[changed.code] = changed
        state.ticket = booking_ticket(changed, service.restaurant)
        return f"Your booking is changed. It is now for {_short(changed)}, same code."

    async def sorry(error: RuleError) -> llm.ToolResult:
        if isinstance(error, NoTableError):
            ask = "Your old booking has not changed. What other time would you like?"
        else:
            ask = ANYTHING_ELSE
        return say(ctx, f"Sorry. {in_words(error)} {ask}", f"NOT saved. {in_words(error)}")

    summary = (
        f"move {booking.guest_name}'s booking{at_branch(service.restaurant, booking.branch)} "
        f"from {when(booking.starts_at)} for {say_party(booking.party_size)} "
        f"to {when(starts_at)} for {say_party(party_size)}"
    )
    return prepare(ctx, summary, "changed", save, when_refused=sorry)


def describe(state: CallState, booking: Booking) -> str:
    where = at_branch(state.bookings.restaurant, booking.branch)
    return f"a table{where} for {_short(booking)}"


def prepare_cancel(ctx: RunContext[CallState], booking: Booking) -> str:
    state = ctx.userdata

    async def save() -> str:
        cancelled = await state.bookings.cancel(booking.id)
        state.allowed.pop(booking.code, None)
        state.ticket = booking_ticket(cancelled, state.bookings.restaurant)
        return "Your booking is cancelled."

    return prepare(ctx, f"cancel the booking: {describe(state, booking)}", "cancelled", save)


# Helpers


def _short(booking: Booking) -> str:
    return (
        f"{say_party(booking.party_size)} on {when(booking.starts_at)}, name {booking.guest_name}"
    )


def _next_step(
    ctx: RunContext[CallState],
    draft: BookingDraft,
    problems: dict[str, str],
    heard: Sequence[str] = (),
    first: str = "",
) -> llm.ToolResult:
    """Ask for the next missing detail, or read the whole booking back."""
    state = ctx.userdata
    warning = note = ""
    own = _own_booking_then(ctx, draft)
    if own and own.code != draft.told_about:
        draft.told_about = own.code
        warning = (
            f"You already have a booking for {say_party(own.party_size)} at "
            f"{say_time(own.starts_at)} that day. This would be another one."
        )
        note = f" If they meant that booking, code {own.code}, use start_change instead."
    state.ticket = booking_ticket(draft, state.bookings.restaurant)
    missing = draft.next_missing()
    state.show = BRANCHES if missing == "branch" else None
    if missing is None:
        summary = _prepare_booking(ctx, draft)
        return say(
            ctx,
            join(first, warning, f"Let me read that back: {summary}. Is that right?"),
            f"NOT saved yet. It was read back to the caller. If they agree, call confirm.{note}",
        )
    if missing == "notes":
        draft.notes_asked = True
    # Repeating what was understood lets the caller correct it at once.
    before = problems.get(missing) or (f"{', '.join(heard)}." if heard and not problems else "")
    question = QUESTIONS[missing].format(branches=branch_names(state.bookings.restaurant))
    return say(
        ctx,
        join(first, before, warning, question),
        f"Noted. NOT saved yet. The caller was asked for: {missing}.{note}",
    )


def _own_booking_then(ctx: RunContext[CallState], draft: BookingDraft) -> Booking | None:
    """A booking of this caller at the same time. Only one that they have shown a right to."""
    if draft.branch is None or draft.day is None or draft.at is None:
        return None
    service = ctx.userdata.bookings.at(draft.branch)
    starts_at = service.restaurant.moment(draft.day, draft.at)
    return next((b for b in ctx.userdata.allowed.values() if service.overlaps(b, starts_at)), None)


def _prepare_booking(ctx: RunContext[CallState], draft: BookingDraft) -> str:
    """Get a complete booking ready for `confirm`, and return the words that describe it."""
    state = ctx.userdata
    day, at, party_size, name = draft.day, draft.at, draft.party_size, draft.guest_name
    phone, notes = draft.phone, draft.notes or ""
    assert draft.branch and day and at is not None and party_size and name
    service = state.bookings.at(draft.branch)
    restaurant = service.restaurant
    starts_at = restaurant.moment(day, at)
    tried = False

    async def save() -> str:
        nonlocal tried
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
        state.ticket = booking_ticket(booking, restaurant)
        return f"Your table is booked. Your booking code is {say_code(booking.code)}."

    async def sorry(_error: RuleError) -> llm.ToolResult:
        """The caller agreed, but someone else was faster. Offer the nearest times."""
        return _next_step(ctx, draft, await take_back(state.bookings, draft))

    where = at_branch(restaurant, draft.branch)
    summary = f"a table for {say_party(party_size)}{where} on {when(starts_at)}"
    summary += f", under the name {name}"
    if phone and phone != state.caller_phone:
        summary += f", phone number {say_phone(phone, restaurant.phone_region)}"
    if notes:
        summary += f", with the note: {notes.rstrip('.')}"
    prepare(ctx, summary, "booked", save, correct_with="note_details", when_refused=sorry)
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


def _ranges(slots: list[datetime], step_minutes: int) -> str:
    """ "12 noon to 2 PM, 7 PM to 9 PM" is shorter than thirty separate times."""
    ranges: list[list[datetime]] = []
    for slot in slots:
        if ranges and (slot - ranges[-1][-1]).total_seconds() == step_minutes * 60:
            ranges[-1].append(slot)
        else:
            ranges.append([slot])
    return ", ".join(
        say_time(group[0]) if len(group) == 1 else f"{say_time(group[0])} to {say_time(group[-1])}"
        for group in ranges
    )
