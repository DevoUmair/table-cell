"""Orders of food over the phone: what the guest hears, and what reaches the kitchen."""

from __future__ import annotations

from datetime import datetime

import pytest

from tablecall.agent.order_flow import ORDER_QUESTIONS
from tablecall.agent.prompt import instructions
from tablecall.agent.restaurant_agent import RestaurantAgent
from tablecall.agent.talk import ANYTHING_ELSE
from tablecall.customers import CustomerBook

from .conversation import CALLER
from .scripted_llm import Call, RunOn

ORDER = {
    "items": ["2 x Chicken Kottu, large, less spicy", "1 x Ceylon Tea"],
    "finished": True,
    "kind": "pickup",
    "guest_name": "Nimal",
    "notes": "no nuts",
}
READ_BACK = (
    "Let me read that back: 2 large Chicken Kottu, less spicy and 1 Ceylon Tea, for pickup, "
    "under the name Nimal, with the note: no nuts. That is 4,200 rupees, ready at about 7:25 PM. "
    "Is that right?"
)


@pytest.fixture(autouse=True)
def evening(monkeypatch, restaurant):
    """Friday, 7 PM: every branch is open."""
    now = datetime(2027, 1, 1, 19, 0, tzinfo=restaurant.tz)
    monkeypatch.setattr(type(restaurant), "now", lambda _self: now)


async def ordered(pool) -> int:
    return await pool.fetchval("SELECT count(*) FROM orders WHERE status <> 'cancelled'")


async def test_an_order_in_one_breath(call, orders, pool):
    talk = await call()
    await talk.guest(
        "Two large chicken kottu, a tea, for pickup, Nimal", Call("note_order", **ORDER)
    )
    assert talk.heard == READ_BACK and await ordered(pool) == 0

    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    code = ", ".join(order.code)
    assert talk.heard == (
        f"Thank you, your order is placed. Your order code is {code}. It will be ready at about "
        f"7:25 PM, and you pay when you get it. {ANYTHING_ELSE}"
    )
    assert (order.status, order.kind, order.total) == ("new", "pickup", 420_000)
    assert (order.source, order.call_id, order.notes) == ("phone", "call-0", "no nuts")
    assert talk.state.outcome == "ordered" and talk.state.order_draft is None
    assert talk.state.ticket["code"] == order.code and talk.state.ticket["total"] == 420_000


async def test_the_questions_come_one_at_a_time(call, branches, orders):
    talk = await call(None, channel="browser", at=branches)
    which = "Which branch would you like: Kandy, Colombo or Galle?"
    answers = [
        ("I'd like to order", {}, which),
        ("Galle", {"branch": "Galle"}, ORDER_QUESTIONS["items"]),
        (
            "Two chicken kottu",
            {"items": ["2 x Chicken Kottu"]},
            "Would you like the Chicken Kottu regular or large?",
        ),
        (
            "Large",
            {"items": ["2 x Chicken Kottu, large"]},
            f"2 large Chicken Kottu. {ORDER_QUESTIONS['more']}",
        ),
        ("No, that's all", {"finished": True}, ORDER_QUESTIONS["kind"]),
        ("I will pick it up", {"kind": "pickup"}, ORDER_QUESTIONS["guest_name"]),
        ("Nimal", {"guest_name": "Nimal"}, ORDER_QUESTIONS["phone"]),
        ("077 123 4567", {"phone": "0771234567"}, ORDER_QUESTIONS["notes"]),
        (
            "No",
            {"notes": "none"},
            "Let me read that back: 2 large Chicken Kottu, for pickup at our Galle branch, under "
            "the name Nimal, phone number 0, 7, 7, 1, 2, 3, 4, 5, 6, 7. That is 3,900 rupees, "
            "ready at about 7:25 PM. Is that right?",
        ),
    ]
    for words, details, question in answers:
        await talk.guest(words, Call("note_order", **details))
        assert talk.heard == question
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    assert (order.branch, order.source) == ("galle", "browser")


async def test_an_address_near_another_branch_moves_the_order(call, branches, orders, pool):
    talk = await call(at=branches)
    far = ORDER | {"branch": "Kandy", "kind": "delivery", "address": "3 Hill Street, Jaffna"}
    await talk.guest("Deliver it to Jaffna", Call("note_order", **far))
    assert talk.heard == (
        "2 large Chicken Kottu, less spicy, 1 Ceylon Tea. Sorry, we do not deliver there. "
        f"We deliver around Kandy, Colombo or Galle. {ORDER_QUESTIONS['address']}"
    )
    await talk.guest("45 Galle Road", Call("note_order", address="45 Galle Road, Colombo 3"))
    assert talk.heard.startswith("Our Colombo branch delivers there, so it takes your order.")
    assert "delivered to 45 Galle Road, Colombo 3 from our Colombo branch" in talk.heard
    assert talk.state.for_page()["branch"] == "Colombo"
    assert "That is 4,550 rupees with delivery, with you at about 7:50 PM." in talk.heard
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    assert (order.branch, order.delivery_fee) == ("colombo", 35_000)
    [guest] = await CustomerBook(pool, "LK").search("Nimal")
    assert guest["address"] == "45 Galle Road, Colombo 3"


async def test_a_small_delivery_becomes_a_pickup(call, pool):
    talk = await call()
    tea = ORDER | {"items": ["1 x Ceylon Tea"], "kind": "delivery", "address": "1 Hill St, Kandy"}
    await talk.guest("A tea to my house", Call("note_order", **tea))
    assert talk.heard.endswith(
        "Sorry. We deliver from 1,500 rupees, and this order is 300 rupees. "
        "Would you like to add something, or collect it yourself?"
    )
    await talk.guest("I will come then", Call("note_order", kind="pickup"))
    assert "1 Ceylon Tea, for pickup" in talk.heard and "300 rupees" in talk.heard


async def test_dishes_change_and_every_change_is_said_aloud(call, orders):
    talk = await call()
    await talk.guest(
        "A tea and a burger", Call("note_order", items=["Ceylon Tea", "Chicken Burger"])
    )
    assert talk.heard == f"1 Ceylon Tea, 1 Chicken Burger. {ORDER_QUESTIONS['more']}"
    # A model that forgets a dish is heard at once.
    await talk.guest("Two teas", Call("note_order", items=["2 x Ceylon Tea"]))
    assert talk.heard == f"2 Ceylon Tea, no Chicken Burger. {ORDER_QUESTIONS['more']}"
    [note] = await talk.guest("And a pizza", Call("note_order", items=["2 x Ceylon Tea", "Pizza"]))
    assert talk.heard == f"Sorry, we do not have Pizza. {ORDER_QUESTIONS['more']}"
    assert 'items now: "2 Ceylon Tea"' in note
    await talk.guest("Kottu then", Call("note_order", items=["2 x Ceylon Tea", "Kottu"]))
    assert talk.heard == (
        "Which one would you like: Chicken Kottu, Vegetable Kottu or Cheese Kottu?"
    )
    # An answer about something else does not skip the open question.
    await talk.guest("For pickup", Call("note_order", kind="pickup", finished=True))
    assert talk.heard.startswith("Which one would you like")


async def test_a_dish_that_is_sold_out_is_noticed_before_and_after_the_yes(call, orders, pool):
    await orders.set_sold_out("tea", True)
    talk = await call()
    await talk.guest("Kottu and tea", Call("note_order", **ORDER))
    assert talk.heard == (
        "2 large Chicken Kottu, less spicy, 1 Ceylon Tea. "
        f"Sorry. We have no Ceylon Tea left today. {ORDER_QUESTIONS['more']}"
    )
    await talk.guest("No", Call("note_order", finished=True))
    await orders.set_sold_out("chicken-kottu", True)
    await talk.guest("Yes", Call("confirm"))
    assert talk.heard == (f"Sorry. We have no Chicken Kottu left today. {ORDER_QUESTIONS['items']}")
    assert await ordered(pool) == 0 and talk.state.outcome == "no_action"


async def test_the_model_cannot_confirm_for_the_guest(call, pool):
    talk = await call()
    await talk.guest("Order", RunOn(Call("note_order", **ORDER), Call("confirm")), "Is that right?")
    assert await ordered(pool) == 0
    await talk.guest("No, that is wrong.", Call("confirm"))
    assert talk.heard == "Sorry about that. What should I change?"
    [refused] = await talk.guest("No, three.", Call("confirm"), "What should be different?")
    assert "did not agree" in refused and "note_order" in refused
    assert await ordered(pool) == 0


async def test_a_time_that_does_not_work(call, pool):
    talk = await call()
    await talk.guest("For 7:10", Call("note_order", **ORDER, at="19:10"))
    assert talk.heard.endswith(
        "Sorry. On Friday, 1 January we can have it ready from 7:25 PM to 11:30 PM. "
        "What time would you like it?"
    )
    await talk.guest("At nine", Call("note_order", at="21:00"))
    assert "ready at about 9 PM" in talk.heard
    await talk.guest("No, as soon as you can", Call("note_order", at="soon"))
    assert "ready at about 7:25 PM" in talk.heard


async def test_an_order_while_the_kitchen_is_closed(call, orders, monkeypatch, restaurant, at):
    monkeypatch.setattr(type(restaurant), "now", lambda _self: at(1, 23, 40))
    talk = await call()
    await talk.guest("A tea for pickup", Call("note_order", items=["Ceylon Tea"], kind="pickup"))
    assert talk.heard == (
        "The kitchen is closed now, but I can take your order for Saturday, 2 January, from "
        f"12:25 PM. 1 Ceylon Tea. {ORDER_QUESTIONS['more']}"
    )
    await talk.guest("No", Call("note_order", finished=True, guest_name="Nimal"))
    assert "closed" not in talk.heard
    await talk.guest("No", Call("note_order", notes="none"))
    assert "ready on Saturday, 2 January at 12:25 PM" in talk.heard
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    assert order.ready_at == at(2, 12, 25)


async def test_where_is_my_order(call, orders):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    for status, words in [("new", "waiting for the staff"), ("preparing", "being prepared")]:
        await orders.move_to(order.id, status)
        later = await call()
        [found] = await later.guest("Where is my order?", Call("look_up"), "It is on its way.")
        assert order.code in found and words in found and "4,200 rupees, not paid yet" in found


async def test_a_caller_without_a_number_needs_the_code(call, orders):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    other = await call(None, channel="browser")
    nothing, refused, found = await other.guest(
        "Where is the order of Nimal?",
        Call("look_up"),
        Call("start_cancel", code=order.code),
        Call("look_up", code=order.code),
        "It is being prepared.",
    )
    assert "six-digit code" in nothing and "look_up first" in refused and order.code in found


async def test_cancelling_an_order_until_the_kitchen_starts(call, orders):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    await talk.guest("Yes", Call("confirm"))
    [order] = await orders.open_for_phone(CALLER)
    await talk.guest("Cancel it", Call("start_cancel", code=order.code), "Cancel it?")
    # The kitchen is faster than the yes.
    await orders.move_to(order.id, "preparing")
    await talk.guest("Yes", Call("confirm"))
    assert talk.heard.startswith("Sorry. The kitchen has already started on that order.")
    [late] = await talk.guest("Cancel it!", Call("start_cancel", code=order.code), "Too late.")
    assert "being prepared in the kitchen" in late

    await orders.move_to(order.id, "new")
    await talk.guest("Please cancel", Call("start_cancel", code=order.code), "Cancel it?")
    await talk.guest("Yes", Call("confirm"))
    assert await orders.open_for_phone(CALLER) == []
    assert talk.state.outcome == "order_cancelled" and talk.state.ticket["state"] == "cancelled"


async def test_adding_a_dish_to_an_order(call, orders, pool):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    await talk.guest("Yes", Call("confirm"))
    [before] = await orders.open_for_phone(CALLER)
    items = [*ORDER["items"], "Watalappan"]
    await talk.guest(
        "Add a watalappan",
        Call("change_order", code=before.code),
        Call("note_order", items=items),
    )
    assert talk.heard == f"1 Watalappan. {ORDER_QUESTIONS['more']}"
    await talk.guest("No", Call("note_order", finished=True))
    assert "That is 4,850 rupees" in talk.heard and await ordered(pool) == 1
    await talk.guest("Yes", Call("confirm"))
    assert talk.heard.startswith("Your order is changed, and the code is the same.")
    [after] = await orders.open_for_phone(CALLER)
    assert (after.code, after.total, len(after.lines)) == (before.code, 485_000, 3)
    assert talk.state.outcome == "order_changed"

    await orders.move_to(after.id, "preparing")
    [late] = await talk.guest("One more", Call("change_order", code=after.code), "Too late.")
    assert "Too late" in late


@pytest.mark.parametrize("saved_before_it_broke", [False, True])
async def test_the_database_fails_while_saving_an_order(
    call, orders, pool, monkeypatch, saved_before_it_broke
):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    place = orders.place

    async def broken(**details):
        if saved_before_it_broke:
            await place(**details)
        raise ConnectionResetError("the connection was closed")

    monkeypatch.setattr(orders, "place", broken)
    await talk.guest("Yes", Call("confirm"))
    assert "Shall I try again?" in talk.heard
    monkeypatch.setattr(orders, "place", place)
    await talk.guest("Yes", Call("confirm"))
    assert "your order is placed" in talk.heard and await ordered(pool) == 1


async def test_too_much_goes_to_the_staff(call):
    talk = await call()
    [answer] = await talk.guest(
        "Forty teas", Call("note_order", items=["40 x Ceylon Tea"]), "Shall I take a message?"
    )
    assert "more than 30 portions" in answer


async def test_the_call_does_not_end_in_the_middle_of_an_order(call):
    talk = await call()
    await talk.guest("A tea", Call("note_order", items=["Ceylon Tea"]))
    await talk.guest("That's all", RunOn("Goodbye.", Call("end_call")))
    assert talk.heard.endswith("Would you like to go on with the order, or stop here?")
    assert not talk.hung_up


async def test_a_table_at_another_branch(call, branches, service):
    talk = await call(at=branches)
    await talk.guest("A table", Call("note_details"))
    assert talk.heard == "Which branch would you like: Kandy, Colombo or Galle?"
    # Ten people fit in Colombo only, and Kandy is closed on Monday.
    details = {"day": "2027-01-04", "at": "19:00", "party_size": 10, "guest_name": "Nimal"}
    await talk.guest("Kandy, Monday", Call("note_details", branch="Kandy", **details, notes="cake"))
    assert talk.heard == (
        "Sorry. We are closed on Monday, 4 January. What date would you like to come?"
    )
    await talk.guest("Then Colombo", Call("note_details", branch="Colombo", day="2027-01-04"))
    assert talk.heard.startswith("Colombo, Monday, 4 January.") and "How many" in talk.heard
    await talk.guest("Ten", Call("note_details", party_size=10))
    assert "a table for 10 people at our Colombo branch on Monday, 4 January at 7 PM" in talk.heard
    await talk.guest("Yes", Call("confirm"))
    [booking] = await service.upcoming_for_phone(CALLER)
    assert (booking.branch, booking.table_name) == ("colombo", "C7")
    later = await call(at=branches)
    [moved] = await later.guest(
        "Move it to eight",
        Call("start_change", code=booking.code, day="2027-01-04", at="20:00", party_size=10),
        "Is that right?",
    )
    assert "booking at our Colombo branch from Monday" in moved


async def test_free_tables_of_a_branch(call, branches):
    talk = await call(at=branches)
    monday = {"day": "2027-01-04", "party_size": 4}
    [asks] = await talk.guest("Anything free on Monday for four?", Call("check_tables", **monday))
    assert talk.heard == "Which branch would you like: Kandy, Colombo or Galle?"
    [free] = await talk.guest(
        "Colombo", Call("check_tables", **monday, branch="colombo"), "What time?"
    )
    assert (
        "call check_tables again" in asks and "at our Colombo branch on Monday, 4 January" in free
    )


def test_the_prompt_knows_branches_menu_and_orders(branches, restaurant):
    def text_for(place, branch=None):
        now = place.now()
        return instructions(place, now, branch=branch, caller_phone=None, can_transfer=False)

    first = text_for(branches)
    assert "branches in Kandy, Colombo and Galle" in first and "48 Flower Road" in first
    assert "Kottu" not in first and "12:00" not in first and len(first) < 5000
    text = text_for(branches, "galle")
    assert "The caller chose Galle." in text and "Monday to Tuesday closed" in text
    # The other branches are only names and addresses, without their hours.
    assert "48 Flower Road, Colombo 7" in text and "11:30" not in text
    assert "- Chicken Kottu: regular 1,450, large 1,950 (" in text
    assert "costs 350 rupees, or nothing from 6,000 rupees" in text
    assert "Monday, 4 January: 2027-01-04, closed" in text
    single = text_for(restaurant)
    assert "- Chicken Kottu: regular 1,450" in single and "choose_branch" not in single
    assert "a restaurant at 12 Lake Road, Kandy." in single and "Flower Road" not in single


async def test_an_open_order_is_known_from_the_start(call):
    talk = await call()
    await talk.guest("Order", Call("note_order", **ORDER))
    await talk.guest("Yes", Call("confirm"))
    [code] = talk.state.allowed_orders
    assert code in RestaurantAgent((await call()).state).instructions
    assert code not in RestaurantAgent((await call("+94779999999")).state).instructions
