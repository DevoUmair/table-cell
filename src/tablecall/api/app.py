"""HTTP routes for the public call page and for the staff page."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from livekit import api as livekit_api
from pydantic import AwareDatetime, BaseModel, Field

from .. import db
from ..bookings import MAX_NAME, MAX_NOTES, Booking, BookingError, BookingService, NoTableError
from ..calls import CallLog
from ..measure import TurnLog
from ..restaurant import Restaurant
from ..settings import Settings, get_settings
from .auth import StaffAuth
from .events import ChangeFeed
from .limits import RateLimit


class SignIn(BaseModel):
    password: str = Field(max_length=200)


class NewBooking(BaseModel):
    guest_name: str = Field(min_length=1, max_length=MAX_NAME)
    phone: str | None = Field(default=None, max_length=30)
    party_size: int = Field(ge=1, le=100)
    starts_at: AwareDatetime
    notes: str = Field(default="", max_length=MAX_NOTES)


class BookingChange(BaseModel):
    party_size: int = Field(ge=1, le=100)
    starts_at: AwareDatetime


def _bookings(request: Request) -> BookingService:
    return request.app.state.bookings


def _calls(request: Request) -> CallLog:
    return request.app.state.calls


def _turns(request: Request) -> TurnLog:
    return request.app.state.turns


Bookings = Annotated[BookingService, Depends(_bookings)]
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
            app.state.calls = CallLog(pool)
            app.state.turns = TurnLog(pool)
            app.state.feed = feed
            await feed.start()
            yield
        finally:
            await feed.stop()
            await pool.close()

    app = FastAPI(title="Tablecell", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.exception_handler(BookingError)
    async def booking_error(_: Request, error: BookingError) -> JSONResponse:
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
            "address": restaurant.address,
            "calls": settings.max_browser_calls_per_day > 0,
        }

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
            "today": restaurant.service_day(restaurant.now()),
            "slot_minutes": restaurant.booking.slot_minutes,
            "largest_table": restaurant.largest_table,
            "tables": [table.model_dump() for table in restaurant.tables],
        }

    @staff.get("/days/{day}")
    async def one_day(day: date, service: Bookings) -> dict[str, Any]:
        opening = restaurant.opening(day)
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
        return await service.create(**body.model_dump(), source="staff")

    @staff.put("/bookings/{booking_id}")
    async def change(booking_id: int, body: BookingChange, service: Bookings) -> Booking:
        return await service.change(booking_id, **body.model_dump())

    @staff.post("/bookings/{booking_id}/cancel")
    async def cancel(booking_id: int, service: Bookings) -> Booking:
        return await service.cancel(booking_id)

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
                "llm_fallback": settings.llm_fallback_model,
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
