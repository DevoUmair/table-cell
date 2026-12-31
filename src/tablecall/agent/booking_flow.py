"""The order of a new booking. The model listens, and this decides what to ask next."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time

from ..bookings import BookingError, BookingService, NoTableError
from ..speech import say_time

# Asked from top to bottom, one at a time. To change the order or the words, change them here.
# The date, time and people come first, so nobody spells a name for a time that is full.
QUESTIONS = {
    "day": "What date would you like to come?",
    "at": "What time would you like?",
    "party_size": "How many people will be coming?",
    "guest_name": "What name should I put the booking under?",
    "phone": "What phone number can we reach you on?",
    "notes": "Do you have any allergies or special requests, such as a high chair?",
}

# Models sometimes send words like these instead of leaving a detail out.
_NO_ANSWER = {"", "unknown", "null", "none", "n/a", "not given", "not provided", "not specified"}
_NO_REQUESTS = _NO_ANSWER | {"no", "nope", "nothing", "no requests", "no allergies", "no notes"}


@dataclass
class BookingDraft:
    """What the caller has said about a new booking. None means not known yet."""

    day: date | None = None
    at: time | None = None
    party_size: int | None = None
    guest_name: str | None = None
    phone: str | None = None
    # An empty text means that the caller was asked and has no requests.
    notes: str | None = None
    notes_asked: bool = False

    def next_missing(self) -> str | None:
        return next((name for name in QUESTIONS if getattr(self, name) is None), None)

    def add_notes(self, notes: str) -> None:
        text = notes.strip()
        if text.rstrip(".").lower() not in _NO_REQUESTS:
            self.notes = text
        elif self.notes_asked:
            # "None" counts only as an answer. A model may not decide it before the question.
            self.notes = ""


def answer(text: str | None) -> str | None:
    """What the caller said, or None if the model only filled the gap."""
    words = (text or "").strip()
    return None if words.lower() in _NO_ANSWER else words


def statements(text: str | None) -> str:
    """The sentences that are not questions, because the next question comes right after them."""
    sentences = re.split(r"(?<=[.!?])\s+", answer(text) or "")
    return " ".join(sentence for sentence in sentences if not sentence.endswith("?"))[:200]


async def take_back(service: BookingService, draft: BookingDraft) -> dict[str, str]:
    """Remove a date or time that cannot be booked, and say why, so that it is asked again."""
    if draft.day is None:
        return {}
    try:
        service.check_day(draft.day)
    except BookingError as error:
        draft.day = None
        return {"day": f"Sorry. {error}"}
    if draft.at is None:
        return {}
    starts_at = service.restaurant.moment(draft.day, draft.at)
    try:
        if draft.party_size is None:
            service.check_rules(starts_at, 1)
        else:
            await service.check_available(starts_at, draft.party_size)
    except NoTableError as error:
        if not error.alternatives:
            draft.day = None
            return {"day": "Sorry, we have no table left on that day."}
        draft.at = None
        times = ", ".join(say_time(slot) for slot in error.alternatives)
        return {"at": f"Sorry. {error} The nearest free times that day are {times}."}
    except BookingError as error:
        draft.at = None
        return {"at": f"Sorry. {error}"}
    return {}
