"""What one call knows while it lasts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ..bookings import Booking, BookingService
from ..calls import CallLog, Channel, Outcome
from .booking_flow import BookingDraft


@dataclass
class PendingAction:
    """Something the guest still has to agree to. Nothing is saved before that."""

    summary: str
    outcome: Outcome
    # Saves it, and returns the words that tell the guest so.
    run: Callable[[], Awaitable[str]]
    # How many times the guest had spoken when the agent prepared this.
    prepared_at_turn: int


@dataclass
class CallState:
    call_id: str
    channel: Channel
    caller_phone: str | None
    bookings: BookingService
    log: CallLog
    transfer: Callable[[], Awaitable[None]] | None = None

    # The new booking that the caller is making now, if any.
    draft: BookingDraft | None = None
    pending: PendingAction | None = None
    # How many times the guest had spoken when the agent asked if the call is over.
    asked_to_finish_at_turn: int | None = None
    # Bookings this caller has shown a right to, by their own number or by the code.
    allowed: dict[str, Booking] = field(default_factory=dict)
    wrong_codes: int = 0
    outcome: Outcome = "no_action"
    delays: list[float] = field(default_factory=list)

    async def recognise_caller(self) -> None:
        """Look up the caller's bookings before the talk, so that nobody has to spell a code."""
        if self.caller_phone:
            found = await self.bookings.upcoming_for_phone(self.caller_phone)
            self.allowed.update({booking.code: booking for booking in found})
