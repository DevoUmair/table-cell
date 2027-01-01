"""Fill every branch with made-up guests, bookings, orders and messages, to try everything out.

uv run python scripts/seed_demo.py

It only adds, and it deletes nothing. At the end it prints codes, so that you can call and ask
"where is my order?". The phone numbers are made up too.
"""

import asyncio
import random
from contextvars import ContextVar
from datetime import datetime, timedelta

import asyncpg

from tablecall import db
from tablecall.bookings import BookingError, BookingService
from tablecall.calls import CallLog
from tablecall.customers import CustomerBook
from tablecall.menu import Line
from tablecall.orders import Kind, Order, OrderService
from tablecall.restaurant import Restaurant
from tablecall.settings import get_settings

# Four regular guests for each branch, in the order of restaurant.toml.
GUESTS = ["Nimal", "Aisha", "Ruwan", "Fathima", "Kasun", "Meera", "Daniel", "Yuki", "Priya", "Omar",
          "Hashan", "Dilani"]  # fmt: skip
NOTES = {
    "Aisha": "Birthday in May. Likes a table at the window.",
    "Kasun": "Allergic to nuts.",
    "Priya": "Orders for her office every month.",
}
MESSAGES = [
    ("Priya", "A birthday dinner for fourteen on Saturday evening. Please call back."),
    ("Omar", "Left a blue umbrella at the restaurant yesterday."),
]
SOLD_OUT = "cutlets"


# For the orders of yesterday.
turned_back: ContextVar[datetime | None] = ContextVar("turned_back", default=None)


class Clock(Restaurant):
    """The real rules with a clock that can be turned back."""

    def now(self) -> datetime:
        return turned_back.get() or super().now()


def phone(name: str) -> str:
    return f"+9477000{GUESTS.index(name) + 1:04d}"


def some_dishes(restaurant: Restaurant) -> list[Line]:
    dishes = random.sample(restaurant.menu.items, random.choice([2, 3, 3, 4]))
    return [
        restaurant.menu.priced(dish, random.choice([*dish.sizes] or [""]), random.choice([1, 2, 2]))
        for dish in dishes
    ]


async def add_bookings(service: BookingService, guests: list[str]) -> list[str]:
    """Seven guests a day, for today and the next two days. Returns the codes."""
    restaurant = service.restaurant
    today = restaurant.service_day(restaurant.now())

    async def one_day(offset: int) -> list[str]:
        others = random.sample([name for name in GUESTS if name not in guests], 5)
        codes = []
        for name in [*random.sample(guests, 2), *others]:
            party = random.choice([2, 2, 3, 4, 4, 6])
            free = await service.free_slots(today + timedelta(days=offset), party)
            if not free:
                continue
            try:
                booking = await service.create(
                    guest_name=name,
                    phone=phone(name),
                    party_size=party,
                    starts_at=random.choice(free),
                    source=random.choice(["phone", "browser", "staff"]),
                )
            except BookingError:
                continue
            codes.append(f"{booking.code} ({name}, {booking.starts_at:%a %d %b %H:%M})")
        return codes

    days = await asyncio.gather(*(one_day(offset) for offset in range(3)))
    return [code for day in days for code in day]


async def place(service: OrderService, name: str, kind: Kind, source: str) -> Order:
    restaurant = service.restaurant
    return await service.place(
        kind=kind,
        lines=some_dishes(restaurant),
        guest_name=name,
        phone=phone(name),
        address=f"{random.randint(1, 90)} Temple Road, {restaurant.branch.delivers_to[-1]}"
        if kind == "delivery"
        else "",
        table_name=random.choice(restaurant.branch.tables).name if kind == "table" else None,
        source="staff" if source == "staff" else "phone",
    )


async def finish(service: OrderService, order: Order) -> None:
    """The guest has the food and has paid."""
    last = {"pickup": "ready", "delivery": "on_the_way", "table": "served"}[order.kind]
    await service.move_to(order.id, last)  # type: ignore[arg-type]
    await service.pay([order.id], random.choice(["cash", "card", "card"]))


async def add_yesterday(service: OrderService, guests: list[str]) -> int:
    """Paid orders, so that the sales page has a day to show."""
    restaurant = service.restaurant
    opening = restaurant.opening(restaurant.service_day(restaurant.now()) - timedelta(days=1))
    if opening is None:
        return 0
    kinds: list[Kind] = ["table", "table", "table", "pickup", "pickup", "delivery"]

    async def one(number: int) -> None:
        # Each task has its own clock.
        turned_back.set(opening[0] + (number + 1) * (opening[1] - opening[0]) / 10)
        kind = random.choice(kinds) if restaurant.branch.delivers_to else "table"
        await finish(service, await place(service, random.choice(guests), kind, "staff"))

    await asyncio.gather(*(one(number) for number in range(8)))
    return 8


async def add_today(service: OrderService, guests: list[str]) -> list[str]:
    """One order for each column of the orders page, and a paid one. Returns the open codes."""
    delivery: Kind = "delivery" if service.restaurant.branch.delivers_to else "pickup"

    async def one(name: str, status: str) -> str:
        on_its_way = status == "on_the_way"
        source = "phone" if status == "new" else "staff"
        order = await place(service, name, delivery if on_its_way else "pickup", source)
        if status == "ready" or (on_its_way and delivery == "delivery"):
            await service.move_to(order.id, "on_the_way" if on_its_way else "ready")
        return f"{order.code} ({name}, {status.replace('_', ' ')})"

    steps = zip(guests, ("new", "preparing", "ready", "on_the_way"), strict=True)
    codes = await asyncio.gather(*(one(name, status) for name, status in steps))
    await finish(service, await place(service, guests[0], "pickup", "staff"))
    return codes


async def fill(pool: asyncpg.Pool, restaurant: Restaurant, number: int) -> None:
    branch = restaurant.branches[number]
    start = number * 4 % len(GUESTS)
    guests = GUESTS[start : start + 4]
    orders = OrderService(pool, restaurant).at(branch.id)
    # All at the same time, because a database on the internet needs a moment for each step.
    bookings, before, today = await asyncio.gather(
        add_bookings(BookingService(pool, restaurant).at(branch.id), guests),
        add_yesterday(orders, guests),
        add_today(orders, guests),
    )
    print(
        f"{branch.name}: {len(bookings)} bookings, {before} orders yesterday, "
        f"{len(today) + 1} orders today.\n"
        f"  Orders to ask about: {', '.join(today)}\n"
        f"  Bookings to change or cancel: {', '.join(bookings[:3])}"
    )


async def add_notes(pool: asyncpg.Pool, region: str) -> None:
    """What the staff know about their regular guests. A guest who has notes keeps them."""
    book = CustomerBook(pool, region)
    for name, notes in NOTES.items():
        for guest in await book.search(phone(name)):
            if not guest["notes"]:
                await book.change(
                    guest["id"], name=guest["name"], address=guest["address"], notes=notes
                )


async def add_the_rest(pool: asyncpg.Pool, restaurant: Restaurant) -> None:
    await add_notes(pool, restaurant.phone_region)
    log = CallLog(pool)
    for name, body in MESSAGES:
        await log.leave_message(call_id=None, guest_name=name, phone=phone(name), body=body)
    if item := restaurant.menu.item(SOLD_OUT):
        await OrderService(pool, restaurant).set_sold_out(item.id, True)
        print(f"{item.name} is sold out in {restaurant.branches[0].name}.")
    print(f"There are {len(MESSAGES)} messages for the staff. Everything is made up.")


async def main() -> None:
    settings = get_settings()
    restaurant = Clock.load(settings.restaurant_file)
    pool = await db.connect(settings.database_url, max_size=12)
    try:
        await db.prepare(pool, restaurant)
        numbers = range(len(restaurant.branches))
        await asyncio.gather(*(fill(pool, restaurant, number) for number in numbers))
        await add_the_rest(pool, restaurant)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
