"""The tools for food to take away or to deliver. Prices and times come from `orders.py` only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from livekit.agents import RunContext, ToolError, function_tool, llm

from ..calls import Outcome
from ..customers import MAX_ADDRESS, MAX_NAME, normalise_phone
from ..orders import Kind, Order, OrderService
from ..restaurant import Restaurant, RuleError, either
from ..speech import say_code, say_money, say_phone, say_time
from .booking_flow import answer, in_words, statements
from .order_flow import ORDER_QUESTIONS, STATUS, OrderDraft, closed_notice, take_back_order
from .state import BRANCHES, CallState
from .talk import (
    ANYTHING_ELSE,
    ask_what_is_wrong,
    at_branch,
    branch_names,
    has_digits,
    join,
    only_digits,
    only_said_no,
    parse_time,
    prepare,
    say,
    speakable,
    when,
)
from .ticket import order_ticket

_SOON = {"soon", "asap", "now", "as soon as possible"}


@function_tool
async def note_order(
    ctx: RunContext[CallState],
    items: list[str] | None = None,
    finished: bool | None = None,
    kind: str | None = None,
    branch: str | None = None,
    address: str | None = None,
    at: str | None = None,
    guest_name: str | None = None,
    phone: str | None = None,
    notes: str | None = None,
    side_answer: str | None = None,
) -> llm.ToolResult:
    """Write down what the caller said about an order of food for pickup or delivery. Call this as
    soon as they want to order, and again after each answer or correction. It then speaks to the
    caller itself: it asks the next question, or reads the order back with the total. So say
    nothing in the same turn. Leave out every detail that the caller has not said.

    Args:
        items: Every dish of the whole order, the earlier ones too, each written like
            "2 x Chicken Kottu, large, less spicy". Use the names on the menu. Add a size only if
            the caller said it. Leave items out if the dishes have not changed.
        finished: true when the caller says that they want no more dishes.
        kind: "pickup" or "delivery".
        branch: The branch.
        address: The address for a delivery, with the town.
        at: The 24-hour time as HH:MM, if the caller wants it later. "soon" for as soon as possible.
        guest_name: The name for the order.
        phone: The phone number, only if the caller said one.
        notes: Allergies or wishes for the whole order. Write "none" if the caller was asked and has
            none.
        side_answer: Only if the caller also asked you something, such as the price of a dish: your
            answer in one short sentence. It is spoken before the next question.
    """
    state = ctx.userdata
    restaurant = state.orders.restaurant
    if only_said_no(ctx):
        # Whatever the model wrote down now, the caller did not say it.
        return ask_what_is_wrong(ctx)
    # Everything is read before anything is kept, so a wrong format changes nothing.
    soon = (at or "").strip().lower() in _SOON
    new_at = parse_time(at) if at and answer(at) and not soon else None

    # The details may change now, so an earlier "yes" no longer counts.
    state.pending = None
    draft = state.order_draft or _new_draft(state)
    state.order_draft = draft
    problems: dict[str, str] = {}
    heard: list[str] = []
    moved = ""
    if items is not None:
        before = list(draft.lines)
        heard, problem = draft.set_dishes(restaurant.menu, items)
        try:
            state.orders.check_size(draft.lines)
        except RuleError as error:
            draft.lines = before
            raise ToolError(in_words(error)) from error
        if problem:
            problems["items"] = problems["more"] = problem
        if draft.lines != before:
            draft.finished = False
    elif draft.more_asked and not draft.unclear:
        # They were asked for more dishes and talked about something else. A question, or the name
        # of a branch, does not mean that they want no more.
        went_on = any(answer(said) for said in (kind, address, at, guest_name, phone, notes))
        only_asked = bool(answer(side_answer) or answer(branch))
        draft.finished = draft.finished or went_on or not only_asked
    if finished:
        draft.finished = True
    if wanted := _kind(kind):
        draft.kind = wanted
        if wanted == "delivery" and not restaurant.delivers:
            draft.kind = "pickup"
            heard.append("Sorry, we do not deliver, but you can collect it")
        if draft.kind == "pickup":
            draft.address = None
    if said := answer(branch):
        found = restaurant.find_branch(said)
        if found is None:
            problems["branch"] = "Sorry, we have no branch there."
        elif found.id != draft.branch:
            draft.branch, draft.told_closed = found.id, False
    if (said := answer(address)) and restaurant.delivers:
        deliverer = restaurant.delivering_branch(said)
        if deliverer is None:
            draft.address = None
            problems["address"] = (
                f"Sorry, we do not deliver there. We deliver around {branch_names(restaurant)}."
            )
        else:
            draft.kind, draft.address = "delivery", said[:MAX_ADDRESS]
            if deliverer.id != draft.branch:
                if draft.branch:
                    moved = f"Our {deliverer.name} branch delivers there, so it takes your order."
                draft.branch, draft.told_closed = deliverer.id, False
    if new_at is not None:
        draft.at = new_at
    if soon:
        draft.at, draft.at_asked = None, False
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
    with speakable():
        problems |= await take_back_order(state.orders, draft)
        closed = closed_notice(state.orders, draft)
    return await _next_step(
        ctx, draft, problems, heard, first=join(statements(side_answer), moved, closed)
    )


@function_tool
async def change_order(ctx: RunContext[CallState], code: str) -> str:
    """Open an order of the caller for changes, such as another dish. The kitchen must not have
    started on it.

    Args:
        code: The code of the order.
    """
    state = ctx.userdata
    order = await _current(state, code)
    if order.status != "new":
        raise ToolError(
            f"Too late to change it: the order is {STATUS[order.status]}. "
            "Offer a second order, or a message for the staff."
        )
    with speakable():
        service = state.orders.at(order.branch)
        first = service.time_for(order.kind)
    state.pending = None
    state.order_draft = OrderDraft(
        lines=list(order.lines),
        finished=True,
        more_asked=True,
        kind=order.kind,
        branch=order.branch,
        address=order.address or None,
        at=order.ready_at.time() if order.ready_at > first else None,
        guest_name=order.guest_name,
        phone=order.phone or state.caller_phone,
        notes=order.notes,
        told_closed=True,
        changes=order,
    )
    dishes = "; ".join(f'"{line}"' for line in order.lines)
    return (
        f"Open for changes, nothing is saved yet. items now: {dishes}. If the caller has said what "
        "to change, call note_order with the whole new list of items. If not, ask what to change."
    )


def describe_order(state: CallState, order: Order) -> str:
    """Everything that a guest may ask about their own order."""
    restaurant = state.orders.restaurant
    dishes = either([str(line) for line in order.lines], "and")
    paid = "paid" if order.paid_at else "not paid yet"
    return (
        f"{dishes}, {_where(restaurant, order.kind, order.branch, order.address)}, "
        f"name {order.guest_name}, {STATUS.get(order.status, order.status)}, "
        f"{_ready(state.orders, order.kind, order.ready_at)}, "
        f"{say_money(order.total, restaurant.currency_words)}, {paid}"
    )


async def prepare_cancel_order(ctx: RunContext[CallState], order: Order) -> str:
    state = ctx.userdata
    order = await _current(state, order.code)
    if order.status != "new":
        raise ToolError(
            f"Too late to cancel it: the order is {STATUS[order.status]}. Offer to pass the call "
            "to the staff or to take a message."
        )

    async def save() -> str:
        cancelled = await state.orders.cancel(order.id, by_guest=True)
        state.allowed_orders.pop(order.code, None)
        state.order_draft = None
        state.ticket = order_ticket(cancelled, state.orders)
        return "Your order is cancelled, and there is nothing to pay."

    return prepare(
        ctx, f"cancel the order: {describe_order(state, order)}", "order_cancelled", save
    )


# Helpers


def _new_draft(state: CallState) -> OrderDraft:
    return OrderDraft(
        phone=state.caller_phone,
        branch=state.branch,
        kind=None if state.orders.restaurant.delivers else "pickup",
    )


async def _show(state: CallState, missing: str | None, *, changed: bool) -> None:
    """Put on the call page what helps with the next question: the branches, or the menu. A menu
    that is already there stays, unless a dish has just turned out to be sold out."""
    if missing == "branch":
        state.show = BRANCHES
    elif missing in ("items", "more", "minimum") and state.branch:
        before = state.show if state.show and state.show["view"] == "menu" else {}
        if before and not changed:
            return
        gone = sorted(await state.orders.at(state.branch).sold_out())
        state.show = {"view": "menu", "category": "", "only": None, **before, "sold_out": gone}
    else:
        state.show = None


def _kind(words: str | None) -> str | None:
    text = (answer(words) or "").lower()
    if "deliver" in text:
        return "delivery"
    if any(word in text for word in ("pick", "collect", "take")):
        return "pickup"
    return None


async def _current(state: CallState, code: str) -> Order:
    """The caller's own order as it is now. The kitchen may have moved it since the call began."""
    known = state.allowed_orders.get(only_digits(code))
    order = await state.orders.open_for_code(known.code) if known else None
    if order is None:
        raise ToolError("That is not an open order of this caller. Use look_up first.")
    state.allowed_orders[order.code] = order
    return order


async def _next_step(
    ctx: RunContext[CallState],
    draft: OrderDraft,
    problems: dict[str, str],
    heard: Sequence[str] = (),
    first: str = "",
) -> llm.ToolResult:
    """Ask for the next missing detail, or read the whole order back."""
    state = ctx.userdata
    state.ticket = order_ticket(draft, state.orders)
    now = "; ".join(f'"{line}"' for line in draft.lines) or "none"
    missing = draft.next_missing()
    await _show(state, missing, changed=bool(problems))
    if missing is None:
        summary = _prepare_order(ctx, draft)
        return say(
            ctx,
            join(first, f"Let me read that back: {summary}. Is that right?"),
            "NOT saved yet. It was read back to the caller. If they agree, call confirm. "
            f"items now: {now}.",
        )
    if missing == "notes":
        draft.notes_asked = True
    if missing == "more":
        draft.more_asked = True
    question = ORDER_QUESTIONS[missing].format(branches=branch_names(state.orders.restaurant))
    if missing == "items" and draft.unclear:
        question = draft.unclear
    # Repeating what was understood lets the caller correct it at once.
    before = join(f"{', '.join(heard)}." if heard else "", problems.get(missing, ""))
    return say(
        ctx,
        join(first, before, question),
        f"Noted. NOT saved yet. The caller was asked for: {missing}. items now: {now}.",
    )


def _prepare_order(ctx: RunContext[CallState], draft: OrderDraft) -> str:
    """Get a complete order ready for `confirm`, and return the words that describe it."""
    state = ctx.userdata
    kind: Kind = "delivery" if draft.kind == "delivery" else "pickup"
    name, lines, at = draft.guest_name, tuple(draft.lines), draft.at
    phone, notes, address = draft.phone, draft.notes or "", draft.address or ""
    assert draft.branch and name
    service = state.orders.at(draft.branch)
    restaurant = service.restaurant
    changes = draft.changes
    tried = False

    async def save() -> str:
        nonlocal tried
        # If the connection broke while saving, the order may be there. Do not make a second one.
        there = await service.saved_in_call(state.call_id) if tried and not changes else []
        tried = True
        order = next((o for o in there if o.code not in state.allowed_orders), None)
        if order is None:
            order = await service.place(
                kind=kind,
                lines=lines,
                guest_name=name,
                phone=phone,
                address=address,
                notes=notes,
                at=at,
                source=state.channel,
                call_id=state.call_id,
                instead_of=changes.id if changes else None,
            )
        state.allowed_orders[order.code] = order
        state.order_draft = None
        state.ticket = order_ticket(order, service)
        done = (
            "Your order is changed, and the code is the same."
            if changes
            else f"Thank you, your order is placed. Your order code is {say_code(order.code)}."
        )
        ready = _ready(service, kind, order.ready_at)
        return f"{done} It will be {ready}, and you pay when you get it."

    async def sorry(error: RuleError) -> llm.ToolResult:
        """The caller agreed, but something has changed, such as a dish that is sold out."""
        with speakable():
            problems = await take_back_order(state.orders, draft)
        if problems:
            return await _next_step(ctx, draft, problems)
        state.order_draft = None
        return say(ctx, f"Sorry. {error} {ANYTHING_ELSE}", f"NOT saved. {error}")

    bill = service.bill(kind, lines)
    summary = f"{either([str(line) for line in lines], 'and')}, "
    summary += f"{_where(restaurant, kind, draft.branch, address)}, under the name {name}"
    if phone and phone != state.caller_phone:
        summary += f", phone number {say_phone(phone, restaurant.phone_region)}"
    if notes:
        summary += f", with the note: {notes.rstrip('.')}"
    summary += f". That is {say_money(bill.total, restaurant.currency_words)}"
    if kind == "delivery":
        summary += " with delivery" if bill.delivery_fee else " with free delivery"
    summary += f", {_ready(service, kind, service.time_for(kind, at))}"
    outcome: Outcome = "order_changed" if changes else "ordered"
    prepare(ctx, summary, outcome, save, correct_with="note_order", when_refused=sorry)
    return summary


def _where(restaurant: Restaurant, kind: str, branch_id: str, address: str) -> str:
    if kind == "delivery":
        sender = f" from our {restaurant.branch_name(branch_id)} branch"
        return f"delivered to {address}{sender if restaurant.many_branches else ''}"
    return f"for pickup{at_branch(restaurant, branch_id)}"


def _ready(service: OrderService, kind: str, moment: datetime) -> str:
    """ "ready at about 7:40 PM", with the date if that is not today."""
    today = service.restaurant.now().date() == moment.date()
    clock = f"at about {say_time(moment)}" if today else f"on {when(moment)}"
    return f"{'with you' if kind == 'delivery' else 'ready'} {clock}"
