"""The restaurant's rules: branches, opening hours, tables, and which times can be booked."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from difflib import get_close_matches
from pathlib import Path
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

from .menu import Menu, Money

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class RuleError(Exception):
    """A rule said no. The message is written so that it can be read to the guest."""


class BookingRules(BaseModel):
    duration_minutes: int = Field(gt=0)
    slot_minutes: int = Field(gt=0, le=60)
    min_notice_minutes: int = Field(ge=0)
    max_days_ahead: int = Field(gt=0)

    @field_validator("slot_minutes")
    @classmethod
    def _divides_an_hour(cls, value: int) -> int:
        if 60 % value:
            raise ValueError("slot_minutes must divide 60, such as 15 or 30")
        return value

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.duration_minutes)


class OrderRules(BaseModel):
    pickup_minutes: int = Field(gt=0)
    delivery_minutes: int = Field(gt=0)
    delivery_fee: Money
    free_delivery_from: Money
    min_delivery: Money
    last_order_minutes: int = Field(ge=0)
    max_portions: int = Field(gt=0)
    service_percent: int = Field(ge=0, le=100)


class Table(BaseModel):
    name: str
    seats: int = Field(gt=0)
    area: str


class Branch(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    name: str
    address: str
    directions: str = ""
    parking: str = ""
    phone: str = ""
    delivers_to: list[str] = []
    hours: dict[str, tuple[time, time]]
    tables: Annotated[list[Table], Field(min_length=1)]

    @field_validator("hours")
    @classmethod
    def _real_weekdays(cls, hours: dict[str, tuple[time, time]]) -> dict[str, tuple[time, time]]:
        unknown = set(hours) - set(WEEKDAYS)
        if unknown:
            raise ValueError(f"unknown weekdays in [branches.hours]: {sorted(unknown)}")
        return hours

    @property
    def largest_table(self) -> int:
        return max(table.seats for table in self.tables)


class Restaurant(BaseModel):
    """All branches, seen from one of them. Hours and tables are those of `branch`.

    `at("galle")` is the same restaurant seen from Galle. Without it, the first branch counts.
    """

    name: str
    timezone: str
    phone_region: str
    currency: str
    currency_words: str
    booking: BookingRules
    orders: OrderRules
    branches: Annotated[list[Branch], Field(min_length=1)]
    closed_dates: frozenset[date] = frozenset()
    facts: dict[str, str] = {}
    menu: Menu
    active: str = ""

    @model_validator(mode="after")
    def _check(self) -> Restaurant:
        for what, names in {
            "branches": [branch.id for branch in self.branches],
            "tables": [table.name for branch in self.branches for table in branch.tables],
        }.items():
            if len(names) != len(set(names)):
                raise ValueError(f"two {what} have the same name")
        ZoneInfo(self.timezone)
        return self

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read restaurant.toml, and menu.toml next to it."""
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        data["closed_dates"] = data.pop("closed", {}).get("dates", [])
        data["menu"] = tomllib.loads(path.with_name("menu.toml").read_text(encoding="utf-8"))
        return cls.model_validate(data)

    # Branches

    def at(self, branch_id: str) -> Self:
        if branch_id == self.branch.id:
            return self
        if all(branch.id != branch_id for branch in self.branches):
            raise RuleError("We do not have a branch there.")
        return self.model_copy(update={"active": branch_id})

    @property
    def branch(self) -> Branch:
        return next((b for b in self.branches if b.id == self.active), self.branches[0])

    @property
    def many_branches(self) -> bool:
        return len(self.branches) > 1

    @property
    def delivers(self) -> bool:
        return any(branch.delivers_to for branch in self.branches)

    @property
    def names_to_hear(self) -> list[str]:
        """Names that speech recognition would not expect: the branches, the towns, the dishes."""
        places = [name for b in self.branches for name in (b.name, *b.delivers_to)]
        return list(dict.fromkeys([self.name, *places, *(i.name for i in self.menu.items)]))

    def branch_name(self, branch_id: str) -> str:
        """Also for a branch that is no longer in the config."""
        return next((b.name for b in self.branches if b.id == branch_id), branch_id)

    def find_branch(self, words: str) -> Branch | None:
        """The branch that a guest means by "the one in Kandy"."""
        said = _plain(words)
        for branch in self.branches:
            if {f" {_plain(branch.name)} ", f" {branch.id} "} & _phrases(said):
                return branch
        names = {_plain(branch.name): branch for branch in self.branches}
        close = get_close_matches(said, names, n=1, cutoff=0.7)
        return names[close[0]] if close else None

    def delivering_branch(self, address: str) -> Branch | None:
        """The branch that delivers to an address. The last place in it counts, because a town
        comes after its street: "45 Galle Road, Colombo" is in Colombo.
        """
        said, best = f" {_plain(address)} ", -1
        found: Branch | None = None
        for branch in self.branches:
            for place in branch.delivers_to:
                position = said.rfind(f" {_plain(place)} ")
                if position > best:
                    best, found = position, branch
        if found is not None:
            return found
        # Speech recognition writes "Pera denia" for Peradeniya.
        runs = {run.replace(" ", "") for run in _phrases(said)}
        for branch in self.branches:
            for place in branch.delivers_to:
                if get_close_matches(_plain(place).replace(" ", ""), runs, 1, 0.8):
                    return branch
        return None

    @property
    def largest_table(self) -> int:
        return self.branch.largest_table

    @property
    def largest_table_anywhere(self) -> int:
        return max(branch.largest_table for branch in self.branches)

    # Times

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def opening(self, day: date) -> tuple[datetime, datetime] | None:
        """Opening and closing time for a service day, or None when closed."""
        hours = self.branch.hours.get(WEEKDAYS[day.weekday()])
        if hours is None or day in self.closed_dates:
            return None
        opens = datetime.combine(day, hours[0], self.tz)
        closes = datetime.combine(day, hours[1], self.tz)
        if closes <= opens:
            closes = datetime.combine(day + timedelta(days=1), hours[1], self.tz)
        return opens, closes

    def service_hours(self, day: date) -> tuple[datetime, datetime]:
        """The time that belongs to a service day, from midnight or the last closing time on."""
        starts = datetime.combine(day, time(0), self.tz)
        ends = datetime.combine(day + timedelta(days=1), time(0), self.tz)
        before, today = self.opening(day - timedelta(days=1)), self.opening(day)
        return max(starts, before[1]) if before else starts, max(ends, today[1]) if today else ends

    def slots(self, day: date) -> list[datetime]:
        """Every start time on a day. A booking must end by closing time."""
        opening = self.opening(day)
        if opening is None:
            return []
        # Steps are taken in UTC, so a clock change cannot create a time that does not exist.
        opens, closes = (moment.astimezone(UTC) for moment in opening)
        step = timedelta(minutes=self.booking.slot_minutes)
        starts = []
        while opens + self.booking.duration <= closes:
            starts.append(opens.astimezone(self.tz))
            opens += step
        return starts

    def moment(self, day: date, at: time) -> datetime:
        """A guest's "Friday at 00:15" as a real moment, which can be after Friday's midnight."""
        moment = datetime.combine(day, at, self.tz)
        opening = self.opening(day)
        if opening is not None and moment < opening[0]:
            next_day = datetime.combine(day + timedelta(days=1), at, self.tz)
            if next_day < opening[1]:
                return next_day
        return moment

    def service_day(self, moment: datetime) -> date:
        """The day whose opening hours cover a moment. 00:30 can belong to the night before."""
        local = moment.astimezone(self.tz)
        previous = local.date() - timedelta(days=1)
        opening = self.opening(previous)
        if opening is not None and local < opening[1]:
            return previous
        return local.date()


def either(names: Sequence[str], word: str = "or") -> str:
    """ "Kandy, Colombo or Galle" """
    return f"{', '.join(names[:-1])} {word} {names[-1]}" if len(names) > 1 else "".join(names)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s-]", " ", text.lower()).split())


def _phrases(text: str) -> set[str]:
    """Every run of up to four words, with a space on both sides."""
    words = text.split()
    return {
        f" {' '.join(words[start:end])} "
        for start in range(len(words))
        for end in range(start + 1, min(start + 4, len(words)) + 1)
    }
