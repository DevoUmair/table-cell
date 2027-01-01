"""The menu: what can be ordered, what it costs, and which dish a guest means."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from difflib import get_close_matches
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, model_validator

MAX_LINE_NOTE = 120


def _in_cents(value: Any) -> int:
    """14.50 in the file is 1450 in the code. Whole numbers never lose a cent."""
    cents = Decimal(str(value)) * 100
    if cents != int(cents) or cents < 0:
        raise ValueError(f"{value} is not a price")
    return int(cents)


# An amount of money in hundredths, such as cents.
Money = Annotated[int, BeforeValidator(_in_cents)]
Tag = Literal["vegetarian", "vegan", "spicy"]


class Item(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    name: str = Field(pattern=r"^[^,()]+$")
    price: Money | None = None
    sizes: dict[str, Money] = {}
    about: str = ""
    tags: list[Tag] = []
    also: list[str] = []

    @model_validator(mode="after")
    def _has_one_kind_of_price(self) -> Item:
        if (self.price is None) == (not self.sizes):
            raise ValueError(f"{self.name} needs either a price or sizes")
        return self

    def cost(self, size: str) -> int:
        return self.sizes[size] if self.sizes else self.price or 0


class Category(BaseModel):
    name: str
    items: Annotated[list[Item], Field(min_length=1)]


@dataclass(frozen=True, slots=True)
class Line:
    """One dish of an order. The price is a copy, so an old order never changes with the menu."""

    item_id: str
    name: str
    size: str
    quantity: int
    unit_price: int
    note: str = ""

    @property
    def cost(self) -> int:
        return self.quantity * self.unit_price

    def __str__(self) -> str:
        words = " ".join(word for word in (str(self.quantity), self.size, self.name) if word)
        return f"{words}, {self.note}" if self.note else words


class NotOnMenu(Exception):
    """The dish is not clear. `options` holds the dishes that it could be."""

    def __init__(self, said: str, options: Sequence[Item] = ()) -> None:
        super().__init__(said)
        self.said, self.options = said, list(options)


class NoSize(Exception):
    """The dish is clear, but it has sizes and the guest named none."""

    def __init__(self, item: Item) -> None:
        super().__init__(item.name)
        self.item = item


class Menu(BaseModel):
    categories: Annotated[list[Category], Field(min_length=1)]

    @model_validator(mode="after")
    def _check(self) -> Menu:
        for names in ([i.id for i in self.items], [_plain(i.name) for i in self.items]):
            twice = {name for name in names if names.count(name) > 1}
            if twice:
                raise ValueError(f"on the menu twice: {sorted(twice)}")
        return self

    @property
    def items(self) -> list[Item]:
        return [item for category in self.categories for item in category.items]

    def item(self, item_id: str) -> Item | None:
        return next((item for item in self.items if item.id == item_id), None)

    def category(self, said: str) -> Category | None:
        """The part of the menu that a guest means by "desserts" or "the kottu"."""
        words = set(_plain(said).split()) - {"and"}
        fits = [len(words & set(_plain(category.name).split())) for category in self.categories]
        return self.categories[fits.index(max(fits))] if max(fits) else None

    def find(self, said: str) -> Item:
        """The dish that a guest means, or NotOnMenu with the dishes that come close."""
        words = _plain(said)
        names = {_plain(name): item for item in self.items for name in (item.name, *item.also)}
        if words in names:
            return names[words]
        if not words:
            raise NotOnMenu(said)
        parts = set(words.split())
        # "Kottu" fits three dishes. "Curry fish" has all its words in one name only.
        fits = _unique(item for name, item in names.items() if parts <= set(name.split()))
        if not fits:
            # Speech recognition misspells names such as watalappan.
            fits = _unique(names[name] for name in get_close_matches(words, names, 5, 0.8))
        if len(fits) == 1:
            return fits[0]
        raise NotOnMenu(
            said, fits or _unique(names[name] for name in get_close_matches(words, names, 3, 0.6))
        )

    def line(self, text: str) -> Line:
        """Read "2 x Chicken Kottu, large, less spicy"."""
        match = re.match(r"\s*(?:(\d+)\s*(?:x|\u00d7)?\s+)?(.*)", text, re.IGNORECASE | re.DOTALL)
        assert match is not None
        parts = [part.strip() for part in re.split(r"[,()]", match[2]) if part.strip()]
        if not parts:
            raise NotOnMenu(text)
        name, *extras = parts
        item, size = self._item_and_size(name)
        notes = []
        for extra in extras:
            if extra.lower() in item.sizes:
                size = extra.lower()
            else:
                notes.append(extra)
        return self.priced(item, size, int(match[1] or 1), ", ".join(notes))

    def priced(self, item: Item, size: str, quantity: int, note: str = "") -> Line:
        if item.sizes and size not in item.sizes:
            raise NoSize(item)
        size = size if item.sizes else ""
        note = " ".join(note.split())[:MAX_LINE_NOTE]
        return Line(item.id, item.name, size, quantity, item.cost(size), note)

    def _item_and_size(self, name: str) -> tuple[Item, str]:
        """ "Large chicken kottu" has the size in front of the name."""
        for size in {size for item in self.items for size in item.sizes}:
            rest = re.sub(rf"\b{re.escape(size)}\b", " ", name, flags=re.IGNORECASE)
            if rest != name:
                item = self.find(rest)
                return item, size if size in item.sizes else ""
        return self.find(name), ""


def _unique(items: Iterable[Item]) -> list[Item]:
    return list({item.id: item for item in items}.values())


def _plain(text: str) -> str:
    """Small letters, no punctuation, and no plural: "Samosas" is "samosa"."""
    words = re.sub(r"[^\w\s]", " ", text.lower()).split()
    return " ".join(
        word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        for word in words
        if word not in ("a", "an", "the", "of", "some", "please")
    )
