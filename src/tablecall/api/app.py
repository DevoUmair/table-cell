"""HTTP routes for the public call page and for the staff page."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from livekit import api as livekit_api
from pydantic import AwareDatetime, BaseModel, Field

from .. import db
from ..bookings import Booking, BookingService, NoTableError
from ..calls import CallLog
from ..customers import MAX_ADDRESS, MAX_NAME, MAX_NOTES, Customer, CustomerBook
from ..measure import TurnLog
from ..menu import MAX_LINE_NOTE, Line, NoSize
from ..orders import Kind, Order, OrderError, OrderService, Payment, Status
from ..restaurant import Restaurant, RuleError
from ..settings import Settings, get_settings
from ..speech import say_time
from .auth import StaffAuth
from .events import ChangeFeed
from .limits import RateLimit


class SignIn(BaseModel):
    password: str = Field(max_length=200)


class NewBooking(BaseModel):
    branch: str | None = None
    guest_name: str = Field(min_length=1, max_length=MAX_NAME)
    phone: str | None = Field(default=None, max_length=30)
    party_size: int = Field(ge=1, le=100)
    starts_at: AwareDatetime
    notes: str = Field(default="", max_length=MAX_NOTES)


class BookingChange(BaseModel):
    party_size: int = Field(ge=1, le=100)
    starts_at: AwareDatetime


class NewLine(BaseModel):
    item_id: str
    size: str = ""
    quantity: int = Field(ge=1, le=100)
    note: str = Field(default="", max_length=MAX_LINE_NOTE)


class NewOrder(BaseModel):
    branch: str | None = None
    kind: Kind
    lines: list[NewLine] = Field(min_length=1, max_length=50)
    table_name: str | None = None
    guest_name: str = Field(default="", max_length=MAX_NAME)
    phone: str | None = Field(default=None, max_length=30)
    address: str = Field(default="", max_length=MAX_ADDRESS)
    notes: str = Field(default="", max_length=MAX_NOTES)
    at: time | None = None


class NewStatus(BaseModel):
    status: Status


class TakePayment(BaseModel):
    order_ids: list[int] = Field(min_length=1, max_length=50)
    payment: Payment


class SoldOut(BaseModel):
    branch: str | None = None
    item_id: str
    sold_out: bool


class CustomerChange(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_NAME)
    address: str = Field(default="", max_length=MAX_ADDRESS)
    notes: str = Field(default="", max_length=MAX_NOTES)


def _bookings(request: Request, branch: str | None = None) -> BookingService:
    """The bookings of one branch: `?branch=galle`, or the first one."""
    service: BookingService = request.app.state.bookings
    return service.at(branch) if branch else service


def _orders(request: Request, branch: str | None = None) -> OrderService:
    service: OrderService = request.app.state.orders
    return service.at(branch) if branch else service


def _customers(request: Request) -> CustomerBook:
    return request.app.state.customers


def _calls(request: Request) -> CallLog:
    return request.app.state.calls


def _turns(request: Request) -> TurnLog:
    return request.app.state.turns


Bookings = Annotated[BookingService, Depends(_bookings)]
Orders = Annotated[OrderService, Depends(_orders)]
Customers = Annotated[CustomerBook, Depends(_customers)]
Calls = Annotated[CallLog, Depends(_calls)]
Turns = Annotated[TurnLog, Depends(_turns)]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    restaurant = Restaurant.load(settings.restaurant_file)
    auth = StaffAuth(settings)
    feed = ChangeFeed(settings.database_url)
    tickets = RateLimit(times=20, seconds=10 * 60)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = await db.connect(settings.database_url)
        try:
            await db.prepare(pool, restaurant)
            app.state.pool = pool
            app.state.bookings = BookingService(pool, restaurant)
            app.state.orders = OrderService(pool, restaurant)
            app.state.customers = CustomerBook(pool, restaurant.phone_region)
            app.state.calls = CallLog(pool)
            app.state.turns = TurnLog(pool)
            app.state.feed = feed
            await feed.start()
            yield
        finally:
            await feed.stop()
            await pool.close()

    app = FastAPI(title="Tablecell", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.exception_handler(RuleError)
    async def broken_rule(_: Request, error: RuleError) -> JSONResponse:
        """A broken rule is the user's to fix, so it reaches the page as a sentence."""
        body: dict[str, Any] = {"detail": str(error)}
        if isinstance(error, NoTableError):
            body["alternatives"] = [slot.isoformat() for slot in error.alternatives]
        return JSONResponse(body, status_code=409)

    public = APIRouter(prefix="/api")
    staff = APIRouter(prefix="/api", dependencies=[Depends(auth)])

    @public.get("/health")
    async def health(request: Request) -> dict[str, str]:
        await request.app.state.pool.fetchval("SELECT 1")
        return {"status": "ok"}

    @public.get("/about")
    async def about_for_guests() -> dict[str, Any]:
        """What the public call page shows. Nothing here is private."""
        return {
            "name": restaurant.name,
            "branches": [
                {
                    "id": branch.id,
                    "name": branch.name,
                    "address": branch.address,
                    "today": _open_today(restaurant.at(branch.id)),
                }
                for branch in restaurant.branches
            ],
            "calls": settings.max_browser_calls_per_day > 0,
        }

    @public.get("/menu")
    async def menu() -> dict[str, Any]:
        """For the guests and for the register."""
        return {"currency": restaurant.currency, **restaurant.menu.model_dump()}

    @public.post("/browser-call")
    async def browser_call(log: Calls) -> dict[str, str]:
        """A ticket for one call from the browser, which behaves like a call without a number.

        Nobody signs in for this, so it is limited. The agent checks the daily limit again.
        """
        limit = settings.max_browser_calls_per_day
        if limit == 0:
            raise HTTPException(403, "Calls from this page are turned off.")
        # One less, because this call is not in the list yet.
        if await log.over_limit(None, channel="browser", per_caller=0, in_total=limit - 1):
            raise HTTPException(429, "We have reached our limit of calls for today.")
        if not tickets.take():
            raise HTTPException(429, "Many people are calling. Please try again in a few minutes.")
        return _call_ticket(settings)

    @public.post("/session", status_code=204)
    async def sign_in(body: SignIn, response: Response) -> None:
        auth.sign_in(body.password, response)

    @public.delete("/session", status_code=204)
    async def sign_out(response: Response) -> None:
        auth.sign_out(response)

    @staff.get("/restaurant")
    async def about() -> dict[str, Any]:
        return {
            "name": restaurant.name,
            "timezone": restaurant.timezone,
            "currency": restaurant.currency,
            "slot_minutes": restaurant.booking.slot_minutes,
            "service_percent": restaurant.orders.service_percent,
            "delivery_fee": restaurant.orders.delivery_fee,
            "free_delivery_from": restaurant.orders.free_delivery_from,
            "branches": [
                {
                    "id": branch.id,
                    "name": branch.name,
                    "today": place.service_day(place.now()),
                    "largest_table": branch.largest_table,
                    "delivers": bool(branch.delivers_to),
                    "tables": [table.model_dump() for table in branch.tables],
                }
                for branch in restaurant.branches
                for place in [restaurant.at(branch.id)]
            ],
        }

    @staff.get("/days/{day}")
    async def one_day(day: date, service: Bookings) -> dict[str, Any]:
        opening = service.restaurant.opening(day)
        return {
            "day": day,
            "opens": opening[0] if opening else None,
            "closes": opening[1] if opening else None,
            "bookings": [asdict(booking) for booking in await service.on_day(day)],
        }

    @staff.get("/days/{day}/free")
    async def free(
        day: date, party_size: int, service: Bookings, ignore_booking: int | None = None
    ) -> list[datetime]:
        return await service.free_slots(day, party_size, ignore_booking=ignore_booking)

    @staff.post("/bookings", status_code=201)
    async def create(body: NewBooking, service: Bookings) -> Booking:
        if body.branch:
            service = service.at(body.branch)
        return await service.create(**body.model_dump(exclude={"branch"}), source="staff")

    @staff.put("/bookings/{booking_id}")
    async def change(booking_id: int, body: BookingChange, service: Bookings) -> Booking:
        return await service.change(booking_id, **body.model_dump())

    @staff.post("/bookings/{booking_id}/cancel")
    async def cancel(booking_id: int, service: Bookings) -> Booking:
        return await service.cancel(booking_id)

    @staff.get("/orders")
    async def order_board(service: Orders) -> list[Order]:
        """Open orders of a branch, and what it finished today."""
        return await service.board()

    @staff.post("/orders", status_code=201)
    async def place_order(body: NewOrder, service: Orders) -> Order:
        """The register. The prices come from the menu, never from the page."""
        if body.branch:
            service = service.at(body.branch)
        details = body.model_dump(exclude={"branch", "lines"})
        lines = [_line(restaurant, line) for line in body.lines]
        return await service.place(lines=lines, **details, source="staff")

    @staff.post("/orders/pay")
    async def pay(body: TakePayment, service: Orders) -> list[Order]:
        return await service.pay(body.order_ids, body.payment)

    @staff.post("/orders/{order_id}/undo-payment")
    async def undo_payment(order_id: int, service: Orders) -> Order:
        return await service.undo_payment(order_id)

    @staff.put("/orders/{order_id}/status")
    async def move_order(order_id: int, body: NewStatus, service: Orders) -> Order:
        if body.status == "cancelled":
            return await service.cancel(order_id)
        return await service.move_to(order_id, body.status)

    @staff.get("/sold-out")
    async def sold_out(service: Orders) -> list[str]:
        return sorted(await service.sold_out())

    @staff.put("/sold-out", status_code=204)
    async def set_sold_out(body: SoldOut, service: Orders) -> None:
        if body.branch:
            service = service.at(body.branch)
        await service.set_sold_out(body.item_id, body.sold_out)

    @staff.get("/sales/{day}")
    async def sales(day: date, service: Orders) -> dict[str, Any]:
        return await service.sales(day)

    @staff.get("/customers")
    async def customers(
        book: Customers, search: Annotated[str, Query(max_length=MAX_NAME)] = ""
    ) -> list[dict[str, Any]]:
        return await book.search(search)

    @staff.get("/customers/{customer_id}")
    async def customer(
        customer_id: int, book: Customers, bookings: Bookings, orders: Orders
    ) -> dict[str, Any]:
        """A guest with their last bookings and orders, at every branch."""
        guest = await book.get(customer_id)
        if guest is None:
            raise HTTPException(404, "That customer does not exist.")
        return {
            **asdict(guest),
            "bookings": await bookings.of_guest(guest.phone),
            "orders": await orders.of_guest(guest.phone),
        }

    @staff.put("/customers/{customer_id}")
    async def change_customer(customer_id: int, body: CustomerChange, book: Customers) -> Customer:
        guest = await book.change(customer_id, **body.model_dump())
        if guest is None:
            raise HTTPException(404, "That customer does not exist.")
        return guest

    @staff.get("/calls")
    async def recent_calls(log: Calls) -> list[dict[str, Any]]:
        return [asdict(call) for call in await log.recent()]

    @staff.get("/benchmark")
    async def benchmark(
        log: Turns, days: Annotated[int | None, Query(ge=1, le=3650)] = None
    ) -> dict[str, Any]:
        """The time of every answer, and the models that .env names now."""
        return {
            "in_use": {
                "stt": settings.stt_model,
                "llm": settings.llm_model,
                "llm_next": [model.name for model in settings.language_models()[1:]],
                "tts": settings.tts_model,
            },
            "timezone": restaurant.timezone,
            "turns": await log.recent(days=days),
        }

    @staff.get("/messages")
    async def messages(log: Calls) -> list[dict[str, Any]]:
        return [asdict(message) for message in await log.messages()]

    @staff.post("/messages/{message_id}/done", status_code=204)
    async def message_done(message_id: int, log: Calls) -> None:
        if not await log.mark_done(message_id):
            raise HTTPException(404, "That message is already done.")

    @staff.get("/events")
    async def events() -> StreamingResponse:
        return StreamingResponse(
            feed.stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    app.include_router(public)
    app.include_router(staff)
    return app


def _line(restaurant: Restaurant, line: NewLine) -> Line:
    item = restaurant.menu.item(line.item_id)
    if item is None:
        raise OrderError("That dish is not on the menu.")
    try:
        return restaurant.menu.priced(item, line.size, line.quantity, line.note)
    except NoSize:
        raise OrderError(f"Choose a size for the {item.name}.") from None


def _open_today(place: Restaurant) -> str:
    opening = place.opening(place.service_day(place.now()))
    if opening is None:
        return "Closed today"
    return f"Open today {say_time(opening[0])} to {say_time(opening[1])}"


def _call_ticket(settings: Settings) -> dict[str, str]:
    """Opens one room, with this caller and the agent in it."""
    token = (
        livekit_api.AccessToken(
            settings.livekit_api_key, settings.livekit_api_secret.get_secret_value()
        )
        .with_identity("guest")
        .with_ttl(timedelta(minutes=2))
        .with_grants(
            livekit_api.VideoGrants(
                room_join=True,
                room=f"browser-{secrets.token_hex(6)}",
                can_publish_sources=["microphone"],
            )
        )
        .with_room_config(
            livekit_api.RoomConfiguration(
                agents=[livekit_api.RoomAgentDispatch(agent_name=settings.agent_name)],
                empty_timeout=30,
                max_participants=2,
            )
        )
        .to_jwt()
    )
    return {"url": settings.livekit_public_url or settings.livekit_url, "token": token}
