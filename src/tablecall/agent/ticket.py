"""What the call page shows next to the talk: the booking or the order of this moment.

The guest sees a wrong name or a wrong dish sooner than they hear it.
"""

from __future__ import annotations

from datetime import date, time
from typing import Any

from ..bookings import Booking
from ..orders import Order, OrderService
from ..restaurant import Restaurant
from ..speech import say_date, say_party, say_time
from .booking_flow import BookingDraft
from .order_flow import STATUS, OrderDraft


def booking_ticket(booking: BookingDraft | Booking, restaurant: Restaurant) -> dict[str, Any]:
    day: date | None
    at: time | None
    if isinstance(booking, Booking):
        day, at = booking.starts_at.date(), booking.starts_at.time()
        code, state = booking.code, booking.status
    else:
        day, at, code, state = booking.day, booking.at, "", "open"
    rows = {
        "Branch": restaurant.branch_name(booking.branch) if booking.branch else None,
        "Date": say_date(day) if day else None,
        "Time": say_time(at) if at is not None else None,
        "Guests": say_party(booking.party_size) if booking.party_size else None,
        "Name": booking.guest_name,
        "Phone": booking.phone,
        "Notes": booking.notes,
    }
    return _ticket("booking", state, code, rows)


def order_ticket(order: OrderDraft | Order, service: OrderService) -> dict[str, Any]:
    service = service.at(order.branch) if order.branch else service
    restaurant = service.restaurant
    ready = status = None
    if isinstance(order, Order):
        status = STATUS.get(order.status)
        fee, total, ready = order.delivery_fee, order.total, say_time(order.ready_at)
        code, state = order.code, "cancelled" if order.status == "cancelled" else "confirmed"
    else:
        bill = service.bill(order.kind or "pickup", order.lines)
        fee, total, code, state = bill.delivery_fee, bill.total, "", "open"
        if order.at is not None:
            ready = say_time(order.at)
    rows = {
        "Status": status and status[0].upper() + status[1:],
        "Branch": restaurant.branch_name(order.branch) if order.branch else None,
        "For": {"pickup": "Pickup", "delivery": "Delivery"}.get(order.kind or ""),
        "Address": order.address,
        "Ready": ready and f"About {ready}",
        "Name": order.guest_name,
        "Phone": order.phone,
        "Notes": order.notes,
    }
    lines = [
        {
            "text": f"{line.size} {line.name}".strip(),
            "quantity": line.quantity,
            "note": line.note,
            "cost": line.cost,
        }
        for line in order.lines
    ]
    if fee:
        lines.append({"text": "Delivery", "quantity": 1, "note": "", "cost": fee})
    return _ticket("order", state, code, rows) | {
        "lines": lines,
        "total": total,
        "currency": restaurant.currency,
    }


def _ticket(kind: str, state: str, code: str, rows: dict[str, str | None]) -> dict[str, Any]:
    return {
        "kind": kind,
        "state": state,
        "code": code,
        "rows": [[label, text] for label, text in rows.items() if text],
    }
