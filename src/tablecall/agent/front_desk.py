"""What comes before a booking or an order: the branch, and a look at the menu."""

from __future__ import annotations

import re
from collections.abc import Collection

from livekit.agents import RunContext, function_tool, llm

from ..menu import Category, Item
from ..restaurant import Restaurant, either
from ..speech import say_money
from .booking_flow import QUESTIONS, answer
from .booking_tools import note_details
from .order_flow import ORDER_QUESTIONS
from .order_tools import note_order
from .prompt import about_branch
from .state import CallState
from .talk import ask_branch, branch_names, join, last_words, named_branch, say

WHAT_NEXT = "Would you like to book a table, order food, or hear the menu?"
WHAT_WOULD_YOU_LIKE = "What would you like?"
_ASKED = re.compile(r"\?|^\W*(and )?(what|when|where|how|is|are|do|does)\b", re.IGNORECASE)


@function_tool
async def choose_branch(
    ctx: RunContext[CallState], branch: str, wants: str | None = None
) -> str | llm.ToolResult:
    """Set the branch that this call is about. Call this when the caller names a branch, and when
    they want to go to another one. Do not call it together with note_details, note_order,
    check_tables or show_menu: those take the branch themselves. It speaks to the caller, so say
    nothing in the same turn.

    Args:
        branch: The branch, as the caller named it.
        wants: "question" if the caller also asked something about the branch. You then get the
            answer and tell it. Otherwise leave it out.
    """
    state = ctx.userdata
    found = named_branch(state.bookings.restaurant, branch)
    wish = _wish(wants) or state.wants
    if not wish and _ASKED.search(last_words(ctx)):
        # "And how is it in Galle?" needs an answer, also when the model left that out.
        wish = "question"
    # What the caller has already started goes on, now at this branch.
    if state.order_draft is not None or (wish == "food" and state.draft is None):
        return await note_order(ctx, branch=found.name)
    if state.draft is not None or wish == "table":
        return await note_details(ctx, branch=found.name)
    state.settle(found.id)
    if wish == "menu":
        return await show_menu(ctx)
    if wish == "question":
        return (
            f"The call is now about this branch. {about_branch(found)} "
            "Answer what the caller asked, in one or two short sentences."
        )
    return say(
        ctx,
        f"You are with our {found.name} branch, at {found.address}. {WHAT_NEXT}",
        f"The call is now about {found.name}.",
    )


@function_tool
async def show_menu(
    ctx: RunContext[CallState],
    category: str | None = None,
    diet: str | None = None,
    branch: str | None = None,
) -> llm.ToolResult:
    """Show the menu on the caller's screen and read it out. Call this when they ask what food or
    drinks there are, or want to see or hear the menu. It speaks to the caller itself, so say
    nothing in the same turn.

    Args:
        category: Only if they asked for one part of the menu, such as "Desserts".
        diet: Only if they asked for it: "vegetarian", "vegan" or "spicy".
        branch: The branch, if the caller named it with this question.
    """
    state = ctx.userdata
    if said := answer(branch):
        state.settle(named_branch(state.bookings.restaurant, said).id)
    if state.branch is None:
        state.wants = "menu"
        return ask_branch(ctx, "choose_branch")
    service = state.orders.at(state.branch)
    restaurant, menu = service.restaurant, service.restaurant.menu
    gone = await service.sold_out()
    part = menu.category(answer(category) or "")
    tag = _diet(diet)
    chosen = [
        (group, [item for item in group.items if not tag or _fits(item, tag)])
        for group in ([part] if part else menu.categories)
    ]
    only = [item.id for _, items in chosen for item in items] if tag else None
    state.show = {
        "view": "menu",
        "category": part.name if part else "",
        "only": only,
        "sold_out": sorted(gone),
    }
    on_screen = (
        "You can see it with the prices on your screen." if state.channel == "browser" else ""
    )
    return say(
        ctx,
        join(
            _read_out(restaurant, chosen, gone, tag, prices=bool(part or tag)),
            on_screen,
            _open_question(state),
        ),
        "The menu was shown and read out. If the caller names a dish to order, call note_order.",
    )


def _read_out(
    restaurant: Restaurant,
    chosen: list[tuple[Category, list[Item]]],
    gone: Collection[str],
    tag: str,
    *,
    prices: bool,
) -> str:
    """The names of the dishes, one sentence for each part of the menu. A short list gets prices."""
    sentences = []
    for group, items in chosen:
        left = [item for item in items if item.id not in gone]
        if left:
            names = [_with_price(restaurant, item) if prices else item.name for item in left]
            sentences.append(f"{group.name}: {either(names, 'and')}.")
    if not sentences:
        return f"Sorry, we have nothing {tag} there today." if tag else "Sorry, that is sold out."
    where = f" in {restaurant.branch.name}" if restaurant.many_branches else ""
    return f"Here is our {f'{tag} ' if tag else ''}food{where}. {' '.join(sentences)}"


def _with_price(restaurant: Restaurant, item: Item) -> str:
    currency = restaurant.currency_words
    if not item.sizes:
        return f"{item.name} for {say_money(item.cost(''), currency)}"
    costs = [f"{say_money(cost, currency)} {size}" for size, cost in item.sizes.items()]
    return f"{item.name} for {either(costs)}"


def _open_question(state: CallState) -> str:
    """Goes back to where the caller was before they asked for the menu."""
    draft, questions = state.order_draft or state.draft, QUESTIONS
    if draft is None:
        return WHAT_WOULD_YOU_LIKE
    if state.order_draft is not None:
        questions = ORDER_QUESTIONS
    missing = draft.next_missing()
    if missing is None:
        return "Is it right as I read it back, or should I change something?"
    return questions[missing].format(branches=branch_names(state.bookings.restaurant))


def _wish(words: str | None) -> str:
    text = (answer(words) or "").lower()
    for wish, signs in {
        "menu": ("menu",),
        "table": ("table", "book"),
        "food": ("food", "order"),
        "question": ("question",),
    }.items():
        if any(sign in text for sign in signs):
            return wish
    return ""


def _diet(words: str | None) -> str:
    text = (answer(words) or "").lower()
    return next((tag for tag in ("vegetarian", "vegan", "spicy") if tag in text), "")


def _fits(item: Item, tag: str) -> bool:
    # Vegan food is vegetarian too.
    return tag in item.tags or (tag == "vegetarian" and "vegan" in item.tags)
