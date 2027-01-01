"""The order of a new booking. The model listens, and this decides what to ask next."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time

from ..bookings import BookingError, BookingService, NoTableError
from ..restaurant import RuleError
from ..speech import say_time

# Asked from top to bottom, one at a time. To change the order or the words, change them here.
# The date, time and people come first, so nobody spells a name for a time that is full.
# With a single branch, the first question is never asked.
QUESTIONS = {
    "branch": "Which branch would you like: {branches}?",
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

    branch: str | None = None
    day: date | None = None
    at: time | None = None
    party_size: int | None = None
    guest_name: str | None = None
    phone: str | None = None
    # An empty text means that the caller was asked and has no requests.
    notes: str | None = None
    notes_asked: bool = False
    # The code of the caller's own booking at the same time, once they have been told about it.
    told_about: str | None = None

    def next_missing(self) -> str | None:
        return next((name for name in QUESTIONS if getattr(self, name) is None), None)

    def add_notes(self, notes: str) -> None:
        self.notes = read_notes(notes, self.notes, asked=self.notes_asked)


def read_notes(new: str, old: str | None, *, asked: bool) -> str | None:
    text = new.strip()
    if text.rstrip(".").lower() not in _NO_REQUESTS:
        return text
    # "None" counts only as an answer. A model may not decide it before the question.
    return "" if asked else old


def answer(text: str | None) -> str | None:
    """What the caller said, or None if the model only filled the gap."""
    words = (text or "").strip()
    return None if words.lower() in _NO_ANSWER else words


def statements(text: str | None) -> str:
    """The sentences that are not questions, because the next question comes right after them."""
    sentences = re.split(r"(?<=[.!?])\s+", answer(text) or "")
    return " ".join(sentence for sentence in sentences if not sentence.endswith("?"))[:200]


def in_words(error: RuleError) -> str:
    """Why it is not possible, with the nearest free times if there are any."""
    if isinstance(error, NoTableError) and error.alternatives:
        times = ", ".join(say_time(slot) for slot in error.alternatives)
        return f"{error} The nearest free times that day are {times}."
    return str(error)


async def take_back(service: BookingService, draft: BookingDraft) -> dict[str, str]:
    """Remove a detail that cannot be booked, and say why, so that it is asked again."""
    if draft.branch is None:
        # Each branch has its own hours and tables.
        return {}
    service = service.at(draft.branch)
    problems = {}
    if draft.party_size:
        try:
            service.check_party(draft.party_size)
        except BookingError:
            draft.party_size = None
            largest = service.restaurant.largest_table
            problems["party_size"] = f"Sorry, the largest table at that branch seats {largest}."
    if draft.day is None:
        return problems
    try:
        service.check_day(draft.day)
    except BookingError as error:
        draft.day = None
        return problems | {"day": f"Sorry. {error}"}
    people = draft.party_size or 1
    free = await service.free_slots(draft.day, people)
    if not free:
        # Full, or too late today. No time would work, so do not ask for one.
        draft.day = None
        return problems | {"day": "Sorry, we have no table left on that day."}
    if draft.at is None:
        return problems
    starts_at = service.restaurant.moment(draft.day, draft.at)
    try:
        service.check_rules(starts_at, people)
        if draft.party_size and starts_at not in free:
            raise service.no_table(starts_at, free)
    except BookingError as error:
        draft.at = None
        return problems | {"at": f"Sorry. {in_words(error)}"}
    return problems
