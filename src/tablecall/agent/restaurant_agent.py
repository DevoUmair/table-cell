"""The agent of a call: its tools, and the two steps that stand before anything is saved."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterable
from dataclasses import replace
from typing import Any

import asyncpg
from livekit.agents import Agent, ModelSettings, RunContext, ToolError, function_tool, llm
from livekit.agents.voice.generation import update_instructions

from ..customers import normalise_phone
from ..restaurant import RuleError
from .booking_flow import in_words
from .booking_tools import check_tables, describe, note_details, prepare_cancel, start_change
from .front_desk import choose_branch, show_menu
from .one_question import one_question, one_talking_tool
from .order_tools import change_order, describe_order, note_order, prepare_cancel_order
from .prompt import greeting, instructions
from .state import CallState
from .talk import (
    ANYTHING_ELSE,
    CarefulEndCall,
    ask_what_is_wrong,
    has_digits,
    last_words,
    only_digits,
    only_said_no,
    refused,
    say,
    turns,
)
from .ticket import booking_ticket, order_ticket

logger = logging.getLogger("tablecall.agent")

MAX_WRONG_CODES = 3
_DATABASE_DOWN = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)


class RestaurantAgent(Agent):
    def __init__(self, state: CallState) -> None:
        restaurant = state.bookings.restaurant
        self._call, self._began = state, restaurant.now()
        self._caller_has = _known(state)
        self._texts: dict[str | None, str] = {}
        tools: list = [
            show_menu,
            check_tables,
            note_details,
            start_change,
            note_order,
            change_order,
            look_up,
            start_cancel,
            confirm,
            leave_message,
            CarefulEndCall(
                end_instructions="Thank the caller and say goodbye in one short sentence.",
                ignore_on_enter=True,
            ),
        ]
        if restaurant.many_branches:
            tools.insert(0, choose_branch)
        if state.transfer is not None:
            tools.append(transfer_to_staff)
        super().__init__(instructions=self._text(), tools=tools)

    def _text(self) -> str:
        """The instructions for the branch of this moment. Before the caller has chosen one, they
        hold no menu and no hours, so the model cannot answer for the wrong branch."""
        state = self._call
        if state.branch not in self._texts:
            self._texts[state.branch] = instructions(
                state.bookings.restaurant,
                self._began,
                branch=state.branch,
                caller_phone=state.caller_phone,
                caller_has=self._caller_has,
                can_transfer=state.transfer is not None,
            )
        return self._texts[state.branch]

    async def on_enter(self) -> None:
        # Fixed words: the first sound comes sooner, and the caller always hears that it is an AI.
        self.session.say(greeting(self._call.bookings.restaurant))

    def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterable[Any]:
        # Here and not in the tools, so that it also counts for the rest of the same turn.
        update_instructions(chat_ctx, instructions=self._text(), add_if_missing=True)
        reply = Agent.default.llm_node(self, chat_ctx, tools, model_settings)
        return one_talking_tool(one_question(reply))


@function_tool
async def look_up(ctx: RunContext[CallState], code: str | None = None) -> str:
    """Find the caller's own table bookings and orders, with the status of each order now. Call this
    when they ask about one, and before changing or cancelling it.

    Args:
        code: The six-digit code. Leave it out first: the caller's phone number is tried. Ask for
            the code only if that finds nothing.
    """
    state = ctx.userdata
    if code and has_digits(code):
        if state.wrong_codes >= MAX_WRONG_CODES:
            raise ToolError("Too many wrong codes. Offer to take a message for the staff.")
        booking = await state.bookings.upcoming_for_code(code)
        order = None if booking else await state.orders.open_for_code(code)
        if booking:
            state.allowed[booking.code] = booking
        elif order:
            state.allowed_orders[order.code] = order
        else:
            state.wrong_codes += 1
            raise ToolError("Nothing open has that code. Ask them to repeat it.")
        found = [booking] if booking else [], [order] if order else []
    elif state.caller_phone:
        found = await state.look_up(state.caller_phone)
    else:
        # What they have made in this call needs no code.
        orders = [await state.orders.open_for_code(code) for code in state.allowed_orders]
        found = list(state.allowed.values()), [order for order in orders if order]
    lines = [f"booking, code {b.code}: {describe(state, b)}" for b in found[0]]
    lines += [f"order, code {o.code}: {describe_order(state, o)}" for o in found[1]]
    if not lines:
        raise ToolError("Nothing found for this phone number. Ask for the six-digit code.")
    if len(lines) == 1:
        # The caller sees it too, and the talk goes on at that branch.
        for booking in found[0]:
            state.settle(booking.branch)
            state.ticket = booking_ticket(booking, state.bookings.restaurant)
        for order in found[1]:
            state.settle(order.branch)
            state.ticket = order_ticket(order, state.orders)
    return f"Found {'; '.join(lines)}. If there are several, check which one the caller means."


@function_tool
async def start_cancel(ctx: RunContext[CallState], code: str) -> str:
    """Prepare to cancel a table booking or an order of the caller. This does not cancel it.

    Args:
        code: The code of the booking or the order.
    """
    state, digits = ctx.userdata, only_digits(code)
    if booking := state.allowed.get(digits):
        return prepare_cancel(ctx, booking)
    if order := state.allowed_orders.get(digits):
        return await prepare_cancel_order(ctx, order)
    raise ToolError("Use look_up first.")


@function_tool
async def confirm(ctx: RunContext[CallState]) -> llm.ToolResult:
    """Save what was prepared, and tell the caller. Call this only after the details were read
    back and the caller agreed. Say nothing in the same turn.
    """
    state = ctx.userdata
    pending = state.pending
    if pending is None:
        # Say how to recover: a model that skipped the first step otherwise just apologises.
        raise ToolError(
            "Nothing is waiting to be confirmed, so nothing was saved now. If the caller has "
            "just agreed to something new, call note_details, note_order, start_change or "
            "start_cancel now with the details they gave."
        )
    # The rule in code: the guest must have spoken since the details were prepared.
    if turns(ctx) <= pending.prepared_at_turn:
        raise ToolError(
            f"The caller has not answered yet. Ask if this is right: {pending.summary}."
        )
    # And they must not have said no. A model sometimes hears a yes in any answer.
    if only_said_no(ctx):
        return ask_what_is_wrong(ctx)
    if refused(last_words(ctx)):
        raise ToolError(
            "The caller did not agree, so nothing was saved. If they corrected something, call "
            f"{pending.correct_with or 'start_change'} with it. If not, ask what should be "
            "different."
        )
    # A caller who talks over this moment must not leave something half told.
    ctx.disallow_interruptions()
    state.pending = None
    try:
        words = await pending.run()
    except RuleError as error:
        if pending.when_refused:
            return await pending.when_refused(error)
        return say(ctx, f"Sorry. {error} {ANYTHING_ELSE}", f"NOT saved. {in_words(error)}")
    except _DATABASE_DOWN:
        logger.exception("saving failed")
        state.pending = replace(pending, prepared_at_turn=turns(ctx))
        return say(
            ctx,
            "Sorry, I could not save that because of a technical problem. Shall I try again?",
            "NOT saved. If the caller agrees, call confirm again.",
        )
    # Fixed words, so the code is always read out digit by digit and never made up.
    return say(ctx, f"{words} {ANYTHING_ELSE}", "Saved.", allow_interruptions=False)


@function_tool
async def leave_message(
    ctx: RunContext[CallState], guest_name: str, message: str, phone: str | None = None
) -> str | llm.ToolResult:
    """Write a message for the staff, who will call back. Call this only when the caller has agreed
    to leave one, never because something is unclear.

    Args:
        guest_name: The caller's name.
        message: What they want, in one or two sentences.
        phone: Only if they gave a different number from the one they call from.
    """
    if only_said_no(ctx):
        # A model gave up here once, when the caller only wanted another time.
        return ask_what_is_wrong(ctx)
    state = ctx.userdata
    region = state.bookings.restaurant.phone_region
    contact = normalise_phone(phone, region) if has_digits(phone) else state.caller_phone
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


def _known(state: CallState) -> list[str]:
    """What the caller has, for the instructions. An order moves on, so its status is left out."""
    return [
        f"table booking, code {b.code}: {describe(state, b)}" for b in state.allowed.values()
    ] + [
        f"order, code {o.code}: {', '.join(str(line) for line in o.lines)}"
        for o in state.allowed_orders.values()
    ]
