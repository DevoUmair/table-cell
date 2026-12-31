"""Dates and times the way a person says them, so the voice never reads out "2027-01-02"."""

from __future__ import annotations

from datetime import date, datetime, time

import phonenumbers


def say_date(day: date) -> str:
    return f"{day:%A}, {day.day} {day:%B}"


def say_time(moment: datetime | time) -> str:
    if (moment.hour, moment.minute) == (12, 0):
        return "12 noon"
    if (moment.hour, moment.minute) == (0, 0):
        return "midnight"
    hour = moment.hour % 12 or 12
    half = "AM" if moment.hour < 12 else "PM"
    return f"{hour}:{moment.minute:02d} {half}" if moment.minute else f"{hour} {half}"


def say_party(size: int) -> str:
    return "1 person" if size == 1 else f"{size} people"


def say_code(code: str) -> str:
    """One digit at a time, with a short pause: "4, 0, 7"."""
    return ", ".join(code)


def say_phone(phone: str, region: str) -> str:
    """A saved number the way people there say it: +94771234567 is "0, 7, 7, 1" and so on."""
    number = phonenumbers.parse(phone)
    if phonenumbers.region_code_for_number(number) == region:
        phone = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.NATIONAL)
    return say_code("".join(character for character in phone if character.isdigit()))
