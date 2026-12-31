from datetime import date, datetime, time

import pytest

from tablecall.restaurant import Restaurant
from tablecall.speech import say_code, say_date, say_party, say_time

FRIDAY, MONDAY = date(2027, 1, 1), date(2027, 1, 4)


def test_last_slot_leaves_time_to_eat(restaurant):
    slots = restaurant.slots(FRIDAY)
    assert (slots[0].hour, slots[0].minute) == (12, 0)
    # Friday closes at 23:30, and a table is held for 90 minutes.
    assert (slots[-1].hour, slots[-1].minute) == (22, 0)


def test_closed_on_the_rest_day_and_on_listed_dates(restaurant):
    assert restaurant.slots(MONDAY) == []
    assert restaurant.slots(date(2027, 4, 13)) == []


def test_after_midnight_belongs_to_the_night_before(restaurant):
    late = restaurant.model_copy(update={"hours": {"friday": (time(18), time(2))}})
    moment = late.moment(FRIDAY, time(0, 15))
    assert moment == datetime(2027, 1, 2, 0, 15, tzinfo=late.tz)
    assert late.service_day(moment) == FRIDAY
    assert moment in late.slots(FRIDAY)


def test_slots_skip_an_hour_that_does_not_exist(restaurant):
    """Clocks in Berlin jump from 02:00 to 03:00 on 28 March 2027."""
    berlin = restaurant.model_copy(
        update={"timezone": "Europe/Berlin", "hours": {"sunday": (time(0), time(6))}}
    )
    hours = [slot.hour for slot in berlin.slots(date(2027, 3, 28))]
    assert 2 not in hours and 3 in hours


def test_config_mistakes_are_refused(tmp_path, restaurant):
    text = (restaurant_file := tmp_path / "r.toml") and _config().replace("tuesday", "tusday")
    restaurant_file.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="tusday"):
        Restaurant.load(restaurant_file)


def _config() -> str:
    from .conftest import ROOT

    return (ROOT / "config" / "restaurant.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("clock", "words"),
    [((19, 30), "7:30 PM"), ((9, 0), "9 AM"), ((12, 0), "12 noon"), ((0, 0), "midnight")],
)
def test_times_are_spoken_like_a_person(clock, words):
    assert say_time(datetime(2027, 1, 1, *clock)) == words


def test_other_spoken_forms():
    assert say_date(FRIDAY) == "Friday, 1 January"
    assert say_party(1) == "1 person" and say_party(4) == "4 people"
    assert say_code("407") == "4, 0, 7"
