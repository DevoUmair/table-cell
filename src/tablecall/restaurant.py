"""The restaurant's rules: opening hours, tables, and which times can be booked."""

from __future__ import annotations

import tomllib
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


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


class Table(BaseModel):
    name: str
    seats: int = Field(gt=0)
    area: str


class Restaurant(BaseModel):
    name: str
    address: str
    timezone: str
    phone_region: str
    booking: BookingRules
    hours: dict[str, tuple[time, time]]
    closed_dates: frozenset[date] = frozenset()
    tables: Annotated[list[Table], Field(min_length=1)]
    facts: dict[str, str] = {}

    @model_validator(mode="after")
    def _check(self) -> Restaurant:
        unknown = set(self.hours) - set(WEEKDAYS)
        if unknown:
            raise ValueError(f"unknown weekdays in [hours]: {sorted(unknown)}")
        names = [table.name for table in self.tables]
        if len(names) != len(set(names)):
            raise ValueError("two tables have the same name")
        ZoneInfo(self.timezone)
        return self

    @classmethod
    def load(cls, path: Path) -> Restaurant:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        data["closed_dates"] = data.pop("closed", {}).get("dates", [])
        return cls.model_validate(data)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def largest_table(self) -> int:
        return max(table.seats for table in self.tables)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def opening(self, day: date) -> tuple[datetime, datetime] | None:
        """Opening and closing time for a service day, or None when closed."""
        hours = self.hours.get(WEEKDAYS[day.weekday()])
        if hours is None or day in self.closed_dates:
            return None
        opens = datetime.combine(day, hours[0], self.tz)
        closes = datetime.combine(day, hours[1], self.tz)
        if closes <= opens:
            closes = datetime.combine(day + timedelta(days=1), hours[1], self.tz)
        return opens, closes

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
