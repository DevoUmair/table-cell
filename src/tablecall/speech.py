"""Dates and times the way a person says them, so the voice never reads out "2027-01-02"."""

from __future__ import annotations

import re
from datetime import date, datetime, time

import phonenumbers

_TEENS = [
    *["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
    *["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen"],
    *["eighteen", "nineteen"],
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
# From 100 to 999,999, with or without a comma. Not a part of a time, a decimal or a phone number.
_LARGE_NUMBER = re.compile(r"(?<![\w:.,])[1-9](?:\d{2,5}|\d{0,2},\d{3})(?![\w:]|[.,]\d)")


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


def say_money(cents: int, currency: str) -> str:
    """145000 is "1,450 rupees"."""
    whole, rest = divmod(cents, 100)
    return f"{whole:,}.{rest:02d} {currency}" if rest else f"{whole:,} {currency}"


def say_number(number: int) -> str:
    """4550 is "four thousand five hundred and fifty". For numbers below a million."""
    if number < 20:
        return _TEENS[number]
    if number < 100:
        tens, rest = divmod(number, 10)
        return _TENS[tens] + (f"-{_TEENS[rest]}" if rest else "")
    size, word = (1000, "thousand") if number >= 1000 else (100, "hundred")
    count, rest = divmod(number, size)
    words = f"{say_number(count)} {word}"
    if not rest:
        return words
    return f"{words} {'and ' if rest < 100 else ''}{say_number(rest)}"


def spell_numbers(text: str) -> str:
    """Write large numbers as words, for a voice that stumbles over "4,550"."""
    return _LARGE_NUMBER.sub(lambda found: say_number(int(found[0].replace(",", ""))), text)


def say_code(code: str) -> str:
    """One digit at a time, with a short pause: "4, 0, 7"."""
    return ", ".join(code)


def say_phone(phone: str, region: str) -> str:
    """A saved number the way people there say it: +94771234567 is "0, 7, 7, 1" and so on."""
    number = phonenumbers.parse(phone)
    if phonenumbers.region_code_for_number(number) == region:
        phone = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.NATIONAL)
    return say_code("".join(character for character in phone if character.isdigit()))
