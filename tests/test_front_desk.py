"""First the branch, then the menu, and what the call page shows next to the talk."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from types import SimpleNamespace

import pytest
from livekit.agents import APIStatusError, ErrorEvent

from tablecall.agent.front_desk import WHAT_NEXT, WHAT_WOULD_YOU_LIKE
from tablecall.agent.order_flow import ORDER_QUESTIONS
from tablecall.agent.prompt import greeting
from tablecall.agent.worker import ShortLimits, _watch_errors
from tablecall.orders import OrderService

from .scripted_llm import Call, RunOn

WHICH = "Which branch would you like: Kandy, Colombo or Galle?"


@pytest.fixture(autouse=True)
def evening(monkeypatch, restaurant):
    """Friday, 7 PM: every branch is open."""
    now = datetime(2027, 1, 1, 19, 0, tzinfo=restaurant.tz)
    monkeypatch.setattr(type(restaurant), "now", lambda _self: now)


def shown(talk) -> str:
    show = talk.state.for_page()["show"]
    return show["view"] if show else ""


def rules(talk) -> str:
    """The instructions that the model had for its last answer."""
    return talk.model.contexts[-1].items[0].text_content


def test_the_greeting_asks_for_the_branch_only_when_there_are_several(branches, restaurant):
    assert greeting(branches).endswith("help you with: Kandy, Colombo or Galle?")
    assert greeting(restaurant).endswith("Would you like to book a table, or order food?")


async def test_the_branch_comes_first_and_then_the_model_knows_it(call, branches):
    talk = await call(at=branches)
    assert shown(talk) == "branches" and talk.state.for_page()["branch"] is None
    await talk.guest("Colombo please", Call("choose_branch", branch="colombo"))
    assert "Chicken Kottu" not in rules(talk)
    assert talk.heard == (
        f"You are with our Colombo branch, at 48 Flower Road, Colombo 7. {WHAT_NEXT}"
    )
    assert shown(talk) == "" and talk.state.for_page()["branch"] == "Colombo"
    await talk.guest("Do you have parking?", "There is valet parking in the evening.")
    assert "The caller chose Colombo." in rules(talk) and "Chicken Kottu" in rules(talk)


async def test_a_question_is_answered_in_the_same_turn(call, branches):
    talk = await call(at=branches)
    [about] = await talk.guest(
        "When does Galle open?",
        Call("choose_branch", branch="Galle", wants="question"),
        "On Fridays we open at noon.",
    )
    assert "7 Rampart Street" in about and talk.heard == "On Fridays we open at noon."
    # The answer already comes from the instructions for Galle.
    assert "The caller chose Galle." in rules(talk)


async def test_what_the_caller_wants_waits_for_the_branch(call, branches):
    talk = await call(at=branches)
    await talk.guest("Two teas", Call("note_order", items=["2 x Ceylon Tea"]))
    assert talk.heard == f"2 Ceylon Tea. {WHICH}" and shown(talk) == "branches"
    await talk.guest("Kandy", Call("choose_branch", branch="Kandy"))
    assert talk.heard == ORDER_QUESTIONS["more"] and shown(talk) == "menu"
    assert talk.state.order_draft.branch == "kandy"

    talk = await call(at=branches)
    await talk.guest("A table in Galle", Call("choose_branch", branch="Galle", wants="table"))
    assert "date" in talk.heard and talk.state.draft.branch == "galle"

    talk = await call(at=branches)
    await talk.guest("Food from Galle", Call("choose_branch", branch="Galle", wants="order food"))
    assert talk.heard == ORDER_QUESTIONS["items"] and shown(talk) == "menu"


async def test_two_tools_in_one_breath_ask_one_question(call, branches):
    both = {"branch": "Kandy", "wants": "food"}
    talk = await call(at=branches)
    await talk.guest("Two teas", Call("note_order", items=["2 x Ceylon Tea"]))
    await talk.guest(
        "In Kandy",
        RunOn(Call("choose_branch", **both), Call("note_order", items=["2 x Ceylon Tea"])),
    )
    assert talk.heard == ORDER_QUESTIONS["more"] and talk.state.order_draft.branch == "kandy"

    talk = await call(at=branches)
    await talk.guest(
        "Desserts in Galle?",
        RunOn(Call("show_menu", category="Desserts"), Call("choose_branch", branch="Galle")),
    )
    assert talk.heard.startswith("Here is our food in Galle. Desserts: Watalappan for 650 rupees")
    assert talk.state.for_page()["branch"] == "Galle"


async def test_an_unknown_branch_is_not_guessed(call, branches):
    talk = await call(at=branches)
    [no] = await talk.guest("Jaffna", Call("choose_branch", branch="Jaffna"), "We are in Kandy.")
    assert "no branch there" in no and talk.state.branch is None


async def test_the_whole_menu_is_shown_and_read_out(call, branches, orders):
    await orders.at("kandy").set_sold_out("samosa", True)
    talk = await call(None, channel="browser", at=branches)
    await talk.guest("What food do you have?", Call("show_menu"))
    assert talk.heard == WHICH and shown(talk) == "branches"
    await talk.guest("Kandy", Call("choose_branch", branch="Kandy"))
    assert talk.heard.startswith(
        "Here is our food in Kandy. Starters: Fish Cutlets, Hot Butter Cuttlefish and Lentil Soup. "
        "Kottu and fried rice: Chicken Kottu, Vegetable Kottu,"
    )
    assert talk.heard.endswith(
        "You can see it with the prices on your screen. " + WHAT_WOULD_YOU_LIKE
    )
    # Every dish is in it, and the long list has no prices.
    left = [item.name for item in branches.menu.items if item.id != "samosa"]
    assert all(name in talk.heard for name in left) and "rupees" not in talk.heard
    assert talk.state.for_page()["show"] == {
        "view": "menu",
        "category": "",
        "only": None,
        "sold_out": ["samosa"],
    }


async def test_one_part_of_the_menu_has_prices(call):
    talk = await call()
    await talk.guest("Which desserts?", Call("show_menu", category="desserts"))
    assert talk.heard == (
        "Here is our food. Desserts: Watalappan for 650 rupees, Curd and Treacle for 550 rupees "
        f"and Ice Cream for 500 rupees. {WHAT_WOULD_YOU_LIKE}"
    )
    assert talk.state.show["category"] == "Desserts"
    await talk.guest("The kottu?", Call("show_menu", category="kottu", diet="vegetarian"))
    assert "Vegetable Kottu for 1,150 rupees regular or 1,550 rupees large" in talk.heard
    assert "Chicken" not in talk.heard and talk.state.show["only"] == ["veg-kottu"]
    await talk.guest("Spicy desserts?", Call("show_menu", category="Desserts", diet="spicy"))
    assert talk.heard.startswith("Sorry, we have nothing spicy there today.")


async def test_the_menu_does_not_lose_the_order(call, branches):
    talk = await call(at=branches)
    await talk.guest("A tea in Kandy", Call("note_order", items=["Ceylon Tea"], branch="Kandy"))
    await talk.guest("What desserts are there?", Call("show_menu", category="Desserts"))
    assert talk.heard.endswith(f"Ice Cream for 500 rupees. {ORDER_QUESTIONS['more']}")
    # Asking something does not mean that they want no more dishes.
    await talk.guest("Is it sweet?", Call("note_order", side_answer="Yes, it is sweet."))
    assert talk.heard == f"Yes, it is sweet. {ORDER_QUESTIONS['more']}"
    assert talk.state.show["category"] == "Desserts"
    await talk.guest("No more", Call("note_order", finished=True, kind="pickup"))
    assert talk.heard == ORDER_QUESTIONS["guest_name"] and shown(talk) == ""


async def test_going_to_another_branch_takes_the_order_along(call, branches, pool):
    await OrderService(pool, branches).at("colombo").set_sold_out("tea", True)
    talk = await call(at=branches)
    await talk.guest(
        "Tea and a burger",
        Call("note_order", items=["Ceylon Tea", "Chicken Burger"], branch="Kandy", kind="pickup"),
    )
    await talk.guest("No, in Colombo", Call("choose_branch", branch="Colombo"))
    assert talk.heard == f"Sorry. We have no Ceylon Tea left today. {ORDER_QUESTIONS['more']}"
    assert talk.state.branch == "colombo" and talk.state.ticket["rows"][0] == ["Branch", "Colombo"]


async def test_an_existing_order_needs_no_branch_and_is_shown(call, branches):
    first = await call(at=branches)
    await first.guest(
        "Tea",
        Call(
            "note_order",
            items=["Ceylon Tea"],
            finished=True,
            kind="pickup",
            branch="Colombo",
            guest_name="Nimal",
            notes="no sugar",
        ),
    )
    await first.guest("Yes", Call("confirm"))
    assert ["Status", "Waiting for the staff to accept it"] in first.state.ticket["rows"]
    later = await call(at=branches)
    assert later.state.ticket is None
    await later.guest("Where is my order?", Call("look_up"), "The staff will accept it soon.")
    page = later.state.for_page()
    assert page["branch"] == "Colombo" and page["show"] is None
    assert page["ticket"]["rows"][0] == ["Status", "Waiting for the staff to accept it"]


async def test_a_question_about_a_branch_is_never_skipped(call, branches):
    talk = await call(at=branches)
    await talk.guest(
        "And how is it in Galle on Mondays?",
        Call("choose_branch", branch="Galle"),
        "On Mondays we are closed.",
    )
    assert talk.heard == "On Mondays we are closed."


async def test_one_failure_of_the_model_does_not_end_the_call(call):
    """Limits for one minute are soon over. Two failures in a row are not that."""
    talk = await call()
    goodbyes: list[str] = []

    async def hang_up(words: str) -> None:
        goodbyes.append(words)

    _watch_errors(talk.session, talk.state, hang_up)

    async def fails(words: str) -> str:
        said = len(talk.session.history.items)
        error = SimpleNamespace(recoverable=False)
        talk.session.history.add_message(role="user", content=words)
        talk.session.emit("error", ErrorEvent(error=error, source=talk.model))
        await asyncio.sleep(0.1)
        news = talk.session.history.items[said:]
        return " ".join(i.text_content for i in news if i.role == "assistant")

    await talk.guest("Hi", "Hi!")
    assert await fails("Hello?") == "Sorry, that took too long. Can you say it again, please?"
    await talk.guest("Hello?", "Hi!")
    assert "say it again" in await fails("A table") and not goodbyes
    assert await fails("A table!") == "" and "technical problem" in goodbyes[0]
    assert talk.state.outcome == "failed"


@pytest.mark.parametrize(("status", "short"), [(429, True), (500, False)])
def test_a_used_up_limit_is_one_line_in_the_log(status, short):
    error = APIStatusError("quota", status_code=status)
    record = logging.LogRecord(
        "livekit.agents", logging.WARNING, "", 1, "model failed", (), (type(error), error, None)
    )
    record.llm = "gemini"
    assert ShortLimits().filter(record)
    assert (record.exc_info is None) is short
    assert record.getMessage().endswith("the limit of gemini is used up") is short
