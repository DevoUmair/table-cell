import asyncio

import httpx
import jwt
import pytest

from tablecall.api import app as app_module
from tablecall.api.app import create_app
from tablecall.measure import Turn, TurnLog, now
from tablecall.settings import Settings

from .conftest import DATABASE_URL, ROOT, FixedRestaurant

PASSWORD = "correct horse"


def settings(**changes) -> Settings:
    values = {
        "secure_cookies": True,
        "database_url": DATABASE_URL,
        "restaurant_file": ROOT / "config" / "restaurant.toml",
        "staff_password": PASSWORD,
        "session_secret": "s" * 32,
        "livekit_url": "ws://internal:7880",
        "livekit_public_url": "wss://voice.example.com",
        "livekit_api_secret": "secret" * 8,
    }
    return Settings(_env_file=None, **values | changes)


@pytest.fixture
async def client(pool, monkeypatch):
    monkeypatch.setattr(app_module, "Restaurant", FixedRestaurant)
    app = create_app(settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test/api"
        ) as client,
    ):
        yield client


@pytest.fixture
async def staff(client):
    assert (await client.post("/session", json={"password": PASSWORD})).status_code == 204
    return client


def new_booking(**changes):
    return {"guest_name": "Nimal", "party_size": 8, "starts_at": "2027-01-02T19:00:00+05:30"} | (
        changes
    )


PUBLIC = {"/api/health", "/api/session", "/api/about", "/api/browser-call", "/api/menu"}


async def test_everything_for_staff_needs_a_password(client):
    assert (await client.get("/health")).json() == {"status": "ok"}
    app = client._transport.app
    checked = 0
    for route in _routes(app.router.routes):
        if route.path in PUBLIC:
            continue
        path = route.path.removeprefix("/api").replace("{day}", "2027-01-02")
        for name in ("booking_id", "message_id", "order_id", "customer_id"):
            path = path.replace("{" + name + "}", "1")
        for method in route.methods:
            assert (await client.request(method, path)).status_code == 401, path
            checked += 1
    assert checked >= 20


def _routes(routes):
    """Every API route, also inside included routers."""
    for route in routes:
        if getattr(route, "path", "").startswith("/api") and getattr(route, "methods", None):
            yield route
        elif hasattr(route, "original_router"):
            yield from _routes(route.original_router.routes)


async def test_a_forged_cookie_is_refused(client):
    client.cookies.set("tablecall_staff", "InN0YWZmIg.aaaa.bbbb")
    assert (await client.get("/calls")).status_code == 401


async def test_the_cookie_is_hidden_from_scripts(client):
    response = await client.post("/session", json={"password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert all(word in cookie for word in ("httponly", "secure", "samesite=strict"))


async def test_password_guessing_is_slowed_down(client):
    for _ in range(10):
        assert (await client.post("/session", json={"password": "no"})).status_code == 401
    assert (await client.post("/session", json={"password": PASSWORD})).status_code == 429


@pytest.mark.parametrize("weak", [{"staff_password": "short"}, {"session_secret": ""}])
def test_weak_secrets_stop_the_start(weak):
    with pytest.raises(RuntimeError, match="make_env"):
        create_app(settings(**weak))


async def test_a_booking_from_start_to_end(staff):
    response = await staff.post("/bookings", json=new_booking())
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["table_name"], created["source"]) == ("T6", "staff")

    clash = await staff.post("/bookings", json=new_booking())
    assert clash.status_code == 409 and len(clash.json()["alternatives"]) == 3

    moved = await staff.put(
        f"/bookings/{created['id']}",
        json={"party_size": 7, "starts_at": "2027-01-02T20:00:00+05:30"},
    )
    assert moved.json()["party_size"] == 7

    day = (await staff.get("/days/2027-01-02")).json()
    assert [booking["code"] for booking in day["bookings"]] == [created["code"]]
    assert day["opens"] == "2027-01-02T12:00:00+05:30"

    assert (await staff.post(f"/bookings/{created['id']}/cancel")).json()["status"] == "cancelled"
    assert (await staff.post(f"/bookings/{created['id']}/cancel")).status_code == 409


async def test_a_time_without_a_zone_is_refused(staff):
    body = new_booking(starts_at="2027-01-02T19:00:00")
    assert (await staff.post("/bookings", json=body)).status_code == 422


async def test_a_closed_day_has_no_hours(staff):
    assert (await staff.get("/days/2027-01-04")).json()["opens"] is None


async def test_each_branch_has_its_own_day(staff):
    body = new_booking(starts_at="2027-01-04T19:00:00+05:30", branch="colombo", party_size=10)
    assert (await staff.post("/bookings", json=body)).json()["table_name"] == "C7"
    assert (await staff.post("/bookings", json=body | {"branch": "kandy"})).status_code == 409
    days = {
        branch: (await staff.get(f"/days/2027-01-04?branch={branch}")).json()
        for branch in ("kandy", "colombo")
    }
    assert days["kandy"]["opens"] is None and days["kandy"]["bookings"] == []
    assert len(days["colombo"]["bookings"]) == 1
    assert (await staff.get("/days/2027-01-04?branch=jaffna")).status_code == 409
    about = (await staff.get("/restaurant")).json()
    assert [branch["id"] for branch in about["branches"]] == ["kandy", "colombo", "galle"]


def new_order(**changes):
    lines = [{"item_id": "chicken-kottu", "size": "large", "quantity": 2, "note": "mild"}]
    return {"kind": "table", "table_name": "T3", "lines": lines} | changes


async def test_an_order_at_the_register_from_start_to_end(staff):
    response = await staff.post("/orders", json=new_order())
    assert response.status_code == 201, response.text
    order = response.json()
    # The kitchen gets it at once: nobody has to accept an order of the staff.
    assert (order["status"], order["total"], order["source"]) == ("preparing", 429_000, "staff")
    assert order["lines"][0]["name"] == "Chicken Kottu"

    for status in ("ready", "served"):
        moved = await staff.put(f"/orders/{order['id']}/status", json={"status": status})
        assert moved.json()["status"] == status
    early = await staff.put(f"/orders/{order['id']}/status", json={"status": "done"})
    assert early.status_code == 409 and "not paid" in early.json()["detail"]
    payment = {"order_ids": [order["id"]], "payment": "card"}
    [paid] = (await staff.post("/orders/pay", json=payment)).json()
    assert (paid["status"], paid["payment"]) == ("done", "card")
    assert (await staff.post("/orders/pay", json=payment)).status_code == 409

    sales = (await staff.get("/sales/2027-01-01")).json()
    assert (sales["groups"][0]["total"], sales["dishes"][0]["quantity"]) == (429_000, 2)
    undone = (await staff.post(f"/orders/{order['id']}/undo-payment")).json()
    assert undone["status"] == "served"
    cancelled = await staff.put(f"/orders/{order['id']}/status", json={"status": "cancelled"})
    assert cancelled.json()["status"] == "cancelled"
    assert (await staff.get("/orders")).json()[0]["code"] == order["code"]
    assert (await staff.get("/orders?branch=galle")).json() == []


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"lines": []}, 422),
        ({"lines": [{"item_id": "pizza", "quantity": 1}]}, 409),
        ({"lines": [{"item_id": "chicken-kottu", "quantity": 1}]}, 409),
        ({"lines": [{"item_id": "tea", "quantity": 0}]}, 422),
        ({"table_name": "G1"}, 409),
        ({"kind": "delivery", "table_name": None, "guest_name": "Nimal"}, 409),
        ({"branch": "jaffna"}, 409),
    ],
)
async def test_wrong_orders_are_refused(staff, changes, status):
    assert (await staff.post("/orders", json=new_order(**changes))).status_code == status


async def test_a_dish_is_switched_off_and_on(staff):
    off = {"branch": "galle", "item_id": "tea", "sold_out": True}
    assert (await staff.put("/sold-out", json=off)).status_code == 204
    assert (await staff.get("/sold-out?branch=galle")).json() == ["tea"]
    assert (await staff.get("/sold-out?branch=kandy")).json() == []
    tea = [{"item_id": "tea", "quantity": 1}]
    refused = await staff.post(
        "/orders", json=new_order(branch="galle", table_name="G1", lines=tea)
    )
    assert refused.status_code == 409 and "no Ceylon Tea left" in refused.json()["detail"]
    assert (await staff.put("/sold-out", json=off | {"item_id": "pizza"})).status_code == 409


async def test_a_customer_with_their_history(staff):
    await staff.post("/bookings", json=new_booking(phone="077 123 4567"))
    pickup = {"kind": "pickup", "table_name": None, "guest_name": "N.", "phone": "0771234567"}
    await staff.post("/orders", json=new_order(**pickup))
    [found] = (await staff.get("/customers", params={"search": "0771234567"})).json()
    assert (found["name"], found["bookings"], found["orders"]) == ("Nimal", 1, 1)
    change = {"name": "Nimal Perera", "notes": "Window"}
    assert (await staff.put(f"/customers/{found['id']}", json=change)).json()["notes"] == "Window"
    guest = (await staff.get(f"/customers/{found['id']}")).json()
    assert guest["name"] == "Nimal Perera"
    assert (len(guest["bookings"]), len(guest["orders"][0]["lines"])) == (1, 1)
    assert (await staff.get("/customers/999999")).status_code == 404
    assert (await staff.put("/customers/999999", json=change)).status_code == 404


async def test_messages_can_be_ticked_off_once(staff, log):
    await log.leave_message(call_id=None, guest_name="Nimal", phone=None, body="Call me")
    [message] = (await staff.get("/messages")).json()
    assert (await staff.post(f"/messages/{message['id']}/done")).status_code == 204
    assert (await staff.post(f"/messages/{message['id']}/done")).status_code == 404


async def test_guests_see_only_the_branches_and_the_menu(client):
    about = (await client.get("/about")).json()
    assert (about["name"], about["calls"]) == ("Cinnamon House", True)
    assert [branch["id"] for branch in about["branches"]] == ["kandy", "colombo", "galle"]
    assert about["branches"][2] == {
        "id": "galle",
        "name": "Galle",
        "address": "7 Rampart Street, Galle Fort",
        "today": "Open today 12 noon to 11 PM",
    }
    menu = (await client.get("/menu")).json()
    [samosa, *_] = menu["categories"][0]["items"]
    assert (menu["currency"], samosa["name"], samosa["price"]) == (
        "LKR",
        "Vegetable Samosa",
        45_000,
    )


async def test_a_guest_can_call_without_a_password_but_only_into_one_room(client):
    ticket = (await client.post("/browser-call")).json()
    assert ticket["url"] == "wss://voice.example.com"
    claims = jwt.decode(ticket["token"], options={"verify_signature": False})
    assert claims["video"]["room"].startswith("browser-")
    assert claims["roomConfig"]["agents"] == [{"agentName": "tablecall"}]
    assert not claims["video"].get("roomAdmin")
    assert claims["exp"] - claims["nbf"] <= 120


async def test_many_calls_in_a_short_time_are_refused(client):
    for _ in range(20):
        assert (await client.post("/browser-call")).status_code == 200
    assert (await client.post("/browser-call")).status_code == 429


@pytest.mark.parametrize(("limit", "calls", "status"), [(2, 1, 200), (2, 2, 429), (0, 0, 403)])
async def test_the_daily_limit_of_browser_calls(pool, log, monkeypatch, limit, calls, status):
    monkeypatch.setattr(app_module, "Restaurant", FixedRestaurant)
    for number in range(calls):
        await log.start(f"browser-{number}", caller_phone=None, channel="browser")
        await log.start(f"phone-{number}", caller_phone=None, channel="phone")
    app = create_app(settings(max_browser_calls_per_day=limit))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="https://test/api") as client,
    ):
        assert (await client.post("/browser-call")).status_code == status
        assert (await client.get("/about")).json()["calls"] is (limit > 0)


async def test_a_call_names_the_models_that_answered(staff, pool, log):
    for call_id in ("answered", "silent"):
        await log.start(call_id, caller_phone=None, channel="browser")
    await TurnLog(pool).save(
        [
            Turn("call", "answered", "whisper-base.en", llm, "pocket-tts", now())
            for llm in ("gemini", "groq", "gemini", "")
        ]
    )
    calls = {call["id"]: call for call in (await staff.get("/calls")).json()}
    assert calls["answered"]["stt_model"] == "whisper-base.en"
    assert calls["answered"]["llm_models"] == ["gemini", "groq"]
    assert calls["answered"]["tts_model"] == "pocket-tts"
    assert calls["silent"]["stt_model"] is None and calls["silent"]["llm_models"] is None


async def test_the_benchmark_report(staff, pool):
    turn = Turn("benchmark", None, "tinyasr", "gemini", "pocket-tts", now(), answer_after=1.5)
    await TurnLog(pool).save([turn])
    report = (await staff.get("/benchmark?days=7")).json()
    assert report["in_use"] == {
        "stt": "tinyasr",
        "llm": "gemini-3.5-flash-lite",
        "llm_next": ["gemini-3.1-flash-lite", "gemini-2.5-flash-lite"],
        "tts": "pocket-tts",
    }
    assert report["timezone"] == "Asia/Colombo"
    [row] = report["turns"]
    assert (row["source"], row["answer_after"], row["ttft"]) == ("benchmark", 1.5, None)
    assert (await staff.get("/benchmark?days=0")).status_code == 422


async def test_a_new_booking_reaches_open_pages(staff, service, at):
    feed = _feed(staff)
    stream = feed.stream()
    assert (await anext(stream)).startswith(":")
    # The listener may still be connecting, so book until the page hears of it.
    waiting = asyncio.ensure_future(anext(stream))
    for hour in range(12, 20):
        await service.create(
            guest_name="N", phone=None, party_size=2, starts_at=at(2, hour), source="staff"
        )
        done, _ = await asyncio.wait([waiting], timeout=0.5)
        if done:
            break
    assert waiting.result() == "data: bookings\n\n"
    await stream.aclose()


def _feed(client):
    return client._transport.app.state.feed
