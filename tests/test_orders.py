import asyncio
from datetime import datetime, time

import asyncpg
import pytest

from tablecall.customers import CustomerBook
from tablecall.orders import OrderError, OrderService, SoldOutError

NIMAL = "+94771234567"


@pytest.fixture
def clock(monkeypatch, restaurant):
    """`clock(1, 19)` sets the restaurant's clock to 1 January 2027, 19:00."""

    def set_to(day: int, hour: int, minute: int = 0) -> None:
        moment = datetime(2027, 1, day, hour, minute, tzinfo=restaurant.tz)
        monkeypatch.setattr(type(restaurant), "now", lambda self: moment)

    return set_to


@pytest.fixture
def order(orders):
    async def place(*dishes: str, **details):
        lines = [orders.restaurant.menu.line(dish) for dish in dishes or ["2 Hopper Set"]]
        values = {"kind": "pickup", "guest_name": "Nimal", "phone": NIMAL, "source": "phone"}
        return await orders.place(lines=lines, **values | details)

    return place


async def test_prices_come_from_the_menu(order):
    placed = await order("2 x Chicken Kottu, large, less spicy", "Ceylon Tea")
    assert (placed.subtotal, placed.total, placed.status) == (420_000, 420_000, "new")
    assert [str(line) for line in placed.lines] == [
        "2 large Chicken Kottu, less spicy",
        "1 Ceylon Tea",
    ]
    assert len(placed.code) == 6 and placed.branch == "kandy"


async def test_delivery_costs_a_fee_until_the_order_is_large(order):
    far = {"kind": "delivery", "address": "14 Temple Road, Peradeniya"}
    small = await order("Fish and Chips", **far)
    assert (small.delivery_fee, small.total) == (35_000, 230_000)
    large = await order("4 Fish and Chips", **far)
    assert (large.delivery_fee, large.total) == (0, 780_000)


async def test_service_is_added_at_a_table_only(order):
    meal = await order("2 Hopper Set", kind="table", table_name="T3", source="staff")
    assert (meal.service_charge, meal.total) == (17_000, 187_000)


@pytest.mark.parametrize(
    ("dishes", "details", "words"),
    [
        (["Ceylon Tea"], {"kind": "delivery", "address": "Kandy"}, "deliver from 1,500 rupees"),
        (["2 Hopper Set"], {"kind": "delivery"}, "needs an address"),
        (["31 Ceylon Tea"], {}, "more than 30 portions"),
        (["0 Ceylon Tea"], {}, "at least one portion"),
        (["Ceylon Tea"], {"guest_name": " "}, "needs a name"),
        (["Ceylon Tea"], {"kind": "table", "table_name": "C1"}, "table of this branch"),
        (["Ceylon Tea"], {"at": time(11)}, "from 12:25 PM to 11:30 PM"),
    ],
)
async def test_rules(order, pool, dishes, details, words):
    with pytest.raises(OrderError, match=words):
        await order(*dishes, **details)
    assert await pool.fetchval("SELECT count(*) FROM orders") == 0


@pytest.mark.parametrize(
    ("now", "kind", "ready"),
    [
        ((1, 19, 2), "pickup", (1, 19, 30)),
        ((1, 19, 2), "delivery", (1, 19, 55)),
        # Before opening, and after the last order. Monday is closed.
        ((1, 10, 0), "pickup", (1, 12, 25)),
        ((1, 23, 15), "pickup", (2, 12, 25)),
        ((3, 21, 45), "pickup", (5, 12, 25)),
    ],
)
def test_the_first_time_an_order_can_be_ready(clock, restaurant, at, now, kind, ready):
    clock(*now)
    service = OrderService(None, restaurant)
    assert service.time_for(kind) == at(*ready)
    assert service.open_now() is (now[1] == 19)


def test_a_guest_can_ask_for_a_later_time_that_day(clock, restaurant, at):
    clock(1, 19)
    service = OrderService(None, restaurant)
    assert service.time_for("pickup", time(21)) == at(1, 21)
    with pytest.raises(OrderError, match="from 7:25 PM"):
        service.time_for("pickup", time(19, 10))


async def test_the_way_of_an_order(orders, order):
    placed = await order()
    for status in ("preparing", "ready"):
        assert (await orders.move_to(placed.id, status)).status == status
    with pytest.raises(OrderError, match="not paid"):
        await orders.move_to(placed.id, "done")
    with pytest.raises(OrderError, match="does not fit"):
        await orders.move_to(placed.id, "on_the_way")
    # It is on the counter, so paying also finishes it.
    [paid] = await orders.pay([placed.id], "cash")
    assert (paid.status, paid.payment) == ("done", "cash") and paid.paid_at
    with pytest.raises(OrderError, match="already done"):
        await orders.move_to(placed.id, "ready")

    undone = await orders.undo_payment(placed.id)
    assert (undone.status, undone.payment, undone.paid_at) == ("ready", None, None)


async def test_paying_early_does_not_finish_an_order(orders, order):
    placed = await order()
    [paid] = await orders.pay([placed.id], "card")
    assert paid.status == "new"
    with pytest.raises(OrderError, match="already paid"):
        await orders.pay([placed.id], "card")
    with pytest.raises(OrderError, match="Undo the payment"):
        await orders.cancel(placed.id)


async def test_a_table_pays_everything_together_or_nothing(orders, order):
    table = {"kind": "table", "table_name": "T3", "source": "staff", "guest_name": ""}
    first, second = await order(**table), await order("Ice Cream", **table)
    await orders.move_to(first.id, "served")
    await orders.move_to(second.id, "served")
    await orders.pay([second.id], "cash")
    with pytest.raises(OrderError, match="already done"):
        await orders.pay([first.id, second.id], "card")
    assert [o.code for o in await orders.board() if o.paid_at is None] == [first.code]


async def test_a_guest_can_cancel_until_the_kitchen_starts(orders, order):
    early, late = await order(), await order()
    await orders.move_to(late.id, "preparing")
    assert (await orders.cancel(early.id, by_guest=True)).status == "cancelled"
    with pytest.raises(OrderError, match="already started"):
        await orders.cancel(late.id, by_guest=True)
    assert (await orders.cancel(late.id)).status == "cancelled"
    with pytest.raises(OrderError, match="already cancelled"):
        await orders.cancel(late.id)


async def test_an_order_can_be_replaced_until_the_kitchen_starts(orders, order):
    first = await order("2 Hopper Set")
    second = await order("3 Hopper Set", "Ceylon Tea", instead_of=first.id)
    assert (second.id, second.code, second.total) == (first.id, first.code, 285_000)
    assert len(second.lines) == 2
    await orders.move_to(first.id, "preparing")
    with pytest.raises(OrderError, match="already started"):
        await order("Ceylon Tea", instead_of=first.id)
    assert (await orders.open_for_code(first.code)).total == 285_000


async def test_a_dish_that_is_sold_out_cannot_be_ordered_at_that_branch(pool, branches, orders):
    await orders.set_sold_out("hoppers", True)
    await orders.set_sold_out("hoppers", True)
    lines = [branches.menu.line("Hopper Set"), branches.menu.line("Ceylon Tea")]
    guest = {"kind": "pickup", "lines": lines, "guest_name": "Nimal", "source": "phone"}
    with pytest.raises(SoldOutError, match="no Hopper Set left") as error:
        await orders.place(**guest)
    assert error.value.item_ids == {"hoppers"}
    assert (await OrderService(pool, branches).at("galle").place(**guest)).branch == "galle"
    await orders.set_sold_out("hoppers", False)
    assert (await orders.place(**guest)).branch == "kandy"


async def test_finding_and_the_board(pool, branches, orders, order):
    mine, other = await order(), await order(phone="0779999999")
    far = (
        await OrderService(pool, branches)
        .at("colombo")
        .place(
            kind="pickup",
            lines=[branches.menu.line("Ceylon Tea")],
            guest_name="Nimal",
            phone=NIMAL,
            source="phone",
        )
    )
    assert {o.id for o in await orders.open_for_phone(NIMAL)} == {mine.id, far.id}
    assert (await orders.open_for_code(" ".join(far.code))).id == far.id
    assert [o.id for o in await orders.board()] == [mine.id, other.id]
    await orders.cancel(mine.id)
    assert await orders.open_for_code(mine.code) is None
    # What was finished today stays on the board, so that a wrong button can be undone.
    assert len(await orders.board()) == 2 and len(await orders.of_guest(NIMAL)) == 2


async def test_sales_count_the_money_of_one_day(orders, order, restaurant, clock):
    table = await order("2 Hopper Set", kind="table", table_name="T1", source="staff")
    await orders.pay([table.id], "card")
    await order("Ceylon Tea")
    cancelled = await order("4 Ceylon Tea")
    await orders.cancel(cancelled.id)
    clock(2, 13)
    late = await order("3 Ceylon Tea")
    await orders.pay([late.id], "cash")

    day = await orders.sales(datetime(2027, 1, 1).date())
    [group] = day["groups"]
    assert (group["kind"], group["payment"], group["orders"]) == ("table", "card", 1)
    assert (group["total"], group["service"]) == (187_000, 17_000)
    assert [(dish["name"], dish["quantity"]) for dish in day["dishes"]] == [("Hopper Set", 2)]
    assert day["unpaid"] == {"orders": 1, "total": 30_000}


async def test_the_database_itself_refuses_wrong_sums_and_unpaid_closing(pool, order):
    placed = await order()
    for change in ("total = 1", "status = 'done'", "payment = 'cash'", "table_name = 'T1'"):
        with pytest.raises(asyncpg.CheckViolationError):
            await pool.execute(f"UPDATE orders SET {change} WHERE id = $1", placed.id)


async def test_two_registers_cannot_take_the_same_money(orders, order):
    placed = await order()
    results = await asyncio.gather(
        *(orders.pay([placed.id], "cash") for _ in range(5)), return_exceptions=True
    )
    assert sum(isinstance(result, OrderError) for result in results) == 4


async def test_guests_are_remembered_by_their_number(pool, service, order, at):
    book = CustomerBook(pool, "LK")
    await service.create(
        guest_name="Nimal", phone=NIMAL, party_size=2, starts_at=at(2, 19), source="phone"
    )
    await order("2 Fish and Chips", kind="delivery", address="14 Temple Road, Kandy")
    # Someone else says this number, and an order without an address keeps the known one.
    await order(guest_name="Ruwan")
    await order(phone=None)
    [guest] = await book.search("077 123 4567")
    assert (guest["name"], guest["address"]) == ("Nimal", "14 Temple Road, Kandy")
    assert (guest["bookings"], guest["orders"], guest["spent"]) == (1, 2, 0)
    assert len(await book.search("nim")) == 1 and await book.search("100%") == []

    changed = await book.change(guest["id"], name="Nimal P.", address="", notes="Likes T1")
    assert (await book.get(guest["id"])) == changed and changed.notes == "Likes T1"
    assert await book.change(0, name="x", address="", notes="") is None


async def test_a_failed_booking_remembers_nobody(pool, service, at):
    with pytest.raises(Exception, match="name"):
        await service.create(
            guest_name=" ", phone=NIMAL, party_size=2, starts_at=at(2, 19), source="phone"
        )
    assert await CustomerBook(pool, "LK").search() == []
