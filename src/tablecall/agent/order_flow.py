"""The order of questions for food. The model listens, and this decides what to ask next."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import time

from ..menu import Line, Menu, NoSize, NotOnMenu
from ..orders import Order, OrderError, OrderService, SoldOutError
from ..restaurant import either
from ..speech import say_date, say_time
from .booking_flow import read_notes

# Asked one at a time, in the order of `OrderDraft.next_missing`. Change the words here.
ORDER_QUESTIONS = {
    "branch": "Which branch would you like: {branches}?",
    "items": "What would you like to order?",
    "more": "Would you like anything else?",
    "kind": "Is that for pickup or delivery?",
    "address": "What is the full address, with the town?",
    "minimum": "Would you like to add something, or collect it yourself?",
    "at": "What time would you like it?",
    "guest_name": "What name is the order for?",
    "phone": "What phone number can we reach you on?",
    "notes": "Do you have any allergies or wishes that the kitchen should know about?",
}

# How far a saved order is, in words for the guest.
STATUS = {
    "new": "waiting for the staff to accept it",
    "preparing": "being prepared in the kitchen",
    "ready": "ready",
    "on_the_way": "on its way",
    "served": "served",
}


@dataclass
class OrderDraft:
    """What the caller has said about an order. None means not known yet."""

    lines: list[Line] = field(default_factory=list)
    # The question about a dish that is not clear, such as its size.
    unclear: str = ""
    # The caller wants no more dishes.
    finished: bool = False
    more_asked: bool = False
    kind: str | None = None
    branch: str | None = None
    address: str | None = None
    # None means as soon as possible. It is asked for only after a time that does not work.
    at: time | None = None
    at_asked: bool = False
    too_small: bool = False
    guest_name: str | None = None
    phone: str | None = None
    notes: str | None = None
    notes_asked: bool = False
    told_closed: bool = False
    # The caller's own order that this one replaces.
    changes: Order | None = None

    def next_missing(self) -> str | None:
        # Each branch has its own kitchen, hours and sold-out dishes.
        if self.branch is None:
            return "branch"
        if self.unclear or not self.lines:
            return "items"
        if not self.finished:
            return "more"
        if self.kind is None:
            return "kind"
        if self.kind == "delivery" and self.address is None:
            return "address"
        if self.too_small:
            return "minimum"
        if self.at_asked and self.at is None:
            return "at"
        return next((n for n in ("guest_name", "phone", "notes") if getattr(self, n) is None), None)

    def add_notes(self, notes: str) -> None:
        self.notes = read_notes(notes, self.notes, asked=self.notes_asked)

    def set_dishes(self, menu: Menu, items: Sequence[str]) -> tuple[list[str], str]:
        """Replace the dishes. Returns what changed, and what is wrong with the rest."""
        before, self.lines, self.unclear = self.lines, [], ""
        problem = ""
        for text in items:
            try:
                line = menu.line(text)
            except NoSize as error:
                sizes = either(list(error.item.sizes))
                self.unclear = f"Would you like the {error.item.name} {sizes}?"
            except NotOnMenu as error:
                said = " ".join(error.said.split())[:40]
                if error.options:
                    names = either([item.name for item in error.options[:4]])
                    self.unclear = f"Which one would you like: {names}?"
                elif said:
                    problem = f"Sorry, we do not have {said}."
            else:
                if line.quantity:
                    self.lines.append(line)
        heard = [str(line) for line in self.lines if line not in before]
        kept = {line.item_id for line in self.lines}
        if not self.unclear:
            # Said aloud, so the caller notices if the model has dropped a dish by mistake.
            heard += [f"no {line.name}" for line in before if line.item_id not in kept]
        return heard, problem


async def take_back_order(service: OrderService, draft: OrderDraft) -> dict[str, str]:
    """Remove what the branch cannot do, and say why, so that it is asked again."""
    if draft.branch is None or draft.kind is None:
        return {}
    service, problems = service.at(draft.branch), {}
    try:
        await service.check_in_stock(draft.lines)
    except SoldOutError as error:
        draft.lines = [line for line in draft.lines if line.item_id not in error.item_ids]
        # They may want something else instead.
        draft.finished = False
        problems["more"] = problems["items"] = f"Sorry. {error}"
    draft.too_small = False
    if draft.finished:
        try:
            service.check_minimum(draft.kind, draft.lines)
        except OrderError as error:
            draft.too_small = True
            problems["minimum"] = f"Sorry. {error}"
    service.possible_times(draft.kind)  # Raises when the branch stays closed for weeks.
    if draft.finished:
        try:
            service.time_for(draft.kind, draft.at)
        except OrderError as error:
            draft.at, draft.at_asked = None, True
            problems["at"] = f"Sorry. {error}"
    return problems


def closed_notice(service: OrderService, draft: OrderDraft) -> str:
    """Tell the caller once, and early, that they order for later."""
    if draft.told_closed or draft.branch is None or draft.kind is None:
        return ""
    service = service.at(draft.branch)
    draft.told_closed = True
    if service.open_now():
        return ""
    first, _ = service.possible_times(draft.kind)
    return (
        "The kitchen is closed now, but I can take your order "
        f"for {say_date(first.date())}, from {say_time(first)}."
    )
