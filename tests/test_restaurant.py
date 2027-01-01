from datetime import date, datetime, time

import pytest

from tablecall.restaurant import Restaurant, RuleError
from tablecall.speech import (
    say_code,
    say_date,
    say_money,
    say_party,
    say_time,
    spell_numbers,
)

from .conftest import ROOT

FRIDAY, MONDAY = date(2027, 1, 1), date(2027, 1, 4)


def open_at(restaurant, **hours):
    """The same restaurant with other opening hours."""
    branch = restaurant.branch.model_copy(update={"hours": hours})
    return restaurant.model_copy(update={"branches": [branch]})


def test_last_slot_leaves_time_to_eat(restaurant):
    slots = restaurant.slots(FRIDAY)
    assert (slots[0].hour, slots[0].minute) == (12, 0)
    # Friday closes at 23:30, and a table is held for 90 minutes.
    assert (slots[-1].hour, slots[-1].minute) == (22, 0)


def test_closed_on_the_rest_day_and_on_listed_dates(restaurant):
    assert restaurant.slots(MONDAY) == []
    assert restaurant.slots(date(2027, 4, 13)) == []


def test_after_midnight_belongs_to_the_night_before(restaurant):
    late = open_at(restaurant, friday=(time(18), time(2)))
    moment = late.moment(FRIDAY, time(0, 15))
    assert moment == datetime(2027, 1, 2, 0, 15, tzinfo=late.tz)
    assert late.service_day(moment) == FRIDAY
    assert moment in late.slots(FRIDAY)


def test_slots_skip_an_hour_that_does_not_exist(restaurant):
    """Clocks in Berlin jump from 02:00 to 03:00 on 28 March 2027."""
    berlin = open_at(restaurant, sunday=(time(0), time(6))).model_copy(
        update={"timezone": "Europe/Berlin"}
    )
    hours = [slot.hour for slot in berlin.slots(date(2027, 3, 28))]
    assert 2 not in hours and 3 in hours


def test_config_mistakes_are_refused(tmp_path, restaurant):
    for wrong, right, words in [
        ("tusday", "tuesday", "tusday"),
        ('name = "T1"', 'name = "C1"', "two tables"),
        ('id = "galle"', 'id = "kandy"', "two branches"),
    ]:
        file = tmp_path / "restaurant.toml"
        file.write_text(_config("restaurant").replace(right, wrong), encoding="utf-8")
        (tmp_path / "menu.toml").write_text(_config("menu"), encoding="utf-8")
        with pytest.raises(ValueError, match=words):
            Restaurant.load(file)


def _config(name: str) -> str:
    return (ROOT / "config" / f"{name}.toml").read_text(encoding="utf-8")


def test_every_branch_has_its_own_hours_and_tables(branches):
    assert branches.branch.name == "Kandy" and branches.slots(MONDAY) == []
    colombo = branches.at("colombo")
    assert colombo.slots(MONDAY)[0].hour == 11 and colombo.largest_table == 10
    assert branches.at("galle").largest_table == 6 and branches.largest_table_anywhere == 10
    with pytest.raises(RuleError, match="branch"):
        branches.at("jaffna")


@pytest.mark.parametrize(
    ("words", "found"),
    [
        ("Kandy", "kandy"),
        ("the one in Colombo, please", "colombo"),
        ("Candy", "kandy"),
        ("Gale", "galle"),
        ("Jaffna", None),
        ("", None),
    ],
)
def test_a_branch_is_found_by_the_words_of_a_guest(branches, words, found):
    branch = branches.find_branch(words)
    assert (branch and branch.id) == found


@pytest.mark.parametrize(
    ("address", "found"),
    [
        ("14 Temple Road, Peradeniya", "kandy"),
        ("45 Galle Road, Colombo 3", "colombo"),
        ("45 Galle Road, Bambalapitiya", "colombo"),
        ("8 Church Street, Galle Fort", "galle"),
        ("14 Temple Road, Pera denia", "kandy"),
        ("3 Hill Street, Jaffna", None),
    ],
)
def test_the_last_place_in_an_address_decides_who_delivers(branches, address, found):
    branch = branches.delivering_branch(address)
    assert (branch and branch.id) == found


def test_the_hours_of_a_service_day_never_overlap(branches):
    colombo = branches.at("colombo")
    starts, ends = colombo.service_hours(FRIDAY)
    assert (starts.hour, ends.hour, ends.minute) == (0, 0, 30)
    assert colombo.service_hours(date(2027, 1, 2))[0] == ends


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
    assert say_money(145_000, "rupees") == "1,450 rupees"
    assert say_money(1_405, "dollars") == "14.05 dollars"


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("That is 4,550 rupees.", "That is four thousand five hundred and fifty rupees."),
        ("1950 rupees, or 300", "one thousand nine hundred and fifty rupees, or three hundred"),
        ("12,300 and 6,000", "twelve thousand three hundred and six thousand"),
        ("10,005 or 121", "ten thousand and five or one hundred and twenty-one"),
        # The voice reads these well, or they are not one number.
        ("Your code is 4, 1, 5, 6, 3, 7.", "Your code is 4, 1, 5, 6, 3, 7."),
        ("48 Flower Road at 8:10 PM", "48 Flower Road at 8:10 PM"),
        ("0771234567, 14.05, 2,500.50", "0771234567, 14.05, 2,500.50"),
    ],
)
def test_large_numbers_are_words_for_the_voice(text, spoken):
    assert spell_numbers(text) == spoken


def test_speech_recognition_gets_the_names_of_the_place(branches):
    names = branches.names_to_hear
    assert {"Cinnamon House", "Galle", "Peradeniya", "Chicken Kottu", "Watalappan"} <= set(names)
    assert len(names) == len(set(names))
