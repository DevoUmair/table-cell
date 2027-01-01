"""What one call knows while it lasts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from livekit.agents import llm

from ..bookings import Booking, BookingService
from ..calls import CallLog, Channel, Outcome
from ..orders import Order, OrderService
from ..restaurant import RuleError
from .booking_flow import BookingDraft
from .order_flow import OrderDraft

# The call page then shows all branches, and the guest can tap one.
BRANCHES = {"view": "branches"}


@dataclass
class PendingAction:
    """Something the guest still has to agree to. Nothing is saved before that."""

    summary: str
    outcome: Outcome
    # Saves it, and returns the words that tell the guest so.
    run: Callable[[], Awaitable[str]]
    # How many times the guest had spoken when the agent prepared this.
    prepared_at_turn: int
    # The tool that takes a correction. Empty when there is nothing to correct, as in cancelling.
    correct_with: str = ""
    # What to say when a rule says no at the last moment, such as a table that is gone.
    when_refused: Callable[[RuleError], Awaitable[llm.ToolResult]] | None = None


@dataclass
class CallState:
    call_id: str
    channel: Channel
    caller_phone: str | None
    bookings: BookingService
    orders: OrderService
    log: CallLog
    transfer: Callable[[], Awaitable[None]] | None = None

    # The branch that this call is about. None until the caller has chosen one.
    branch: str | None = None
    # What the caller asked for before that: "menu" or nothing. Bookings and orders have a draft.
    wants: str = ""
    # The new booking and the new order that the caller is making now, if any.
    draft: BookingDraft | None = None
    order_draft: OrderDraft | None = None
    pending: PendingAction | None = None
    # How many times the guest had spoken when the agent asked if the call is over.
    asked_to_finish_at_turn: int | None = None
    # What this caller has shown a right to, by their own number or by the code.
    allowed: dict[str, Booking] = field(default_factory=dict)
    allowed_orders: dict[str, Order] = field(default_factory=dict)
    wrong_codes: int = 0
    outcome: Outcome = "no_action"
    # The booking or order of this moment, for the call page to show.
    ticket: dict[str, Any] | None = None
    # What else the call page shows now: the branches, or the menu.
    show: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        restaurant = self.bookings.restaurant
        if not restaurant.many_branches:
            self.branch = restaurant.branch.id
        elif self.branch is None:
            self.show = BRANCHES

    def settle(self, branch_id: str) -> None:
        """From now on, the call is about this branch."""
        if branch_id != self.branch:
            # The branches, or the menu of another branch with its own sold-out dishes.
            self.show = None
        self.branch, self.wants = branch_id, ""
        for draft in (self.draft, self.order_draft):
            if draft is not None and draft.branch is None:
                draft.branch = branch_id

    def for_page(self) -> dict[str, Any]:
        """Everything that the call page shows next to the talk."""
        name = self.bookings.restaurant.branch_name(self.branch) if self.branch else None
        return {"branch": name, "ticket": self.ticket, "show": self.show}

    @property
    def unfinished(self) -> str:
        """What the caller has started and not finished: "order", "booking" or nothing."""
        if self.order_draft is not None:
            return "order"
        return "booking" if self.draft is not None or self.pending is not None else ""

    async def recognise_caller(self) -> None:
        """Look up the caller before the talk, so that nobody has to spell a code."""
        if self.caller_phone:
            await self.look_up(self.caller_phone)

    async def look_up(self, phone: str) -> tuple[list[Booking], list[Order]]:
        bookings = await self.bookings.upcoming_for_phone(phone)
        orders = await self.orders.open_for_phone(phone)
        self.allowed.update({booking.code: booking for booking in bookings})
        self.allowed_orders.update({order.code: order for order in orders})
        return bookings, orders
