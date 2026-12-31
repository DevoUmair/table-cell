"""Fill today and tomorrow with made-up bookings, so that the staff page has something to show.

uv run python scripts/seed_demo.py
"""

import asyncio
import random
from datetime import timedelta

from tablecall import db
from tablecall.bookings import BookingError, BookingService
from tablecall.restaurant import Restaurant
from tablecall.settings import get_settings

NAMES = ["Nimal", "Aisha", "Ruwan", "Fathima", "Kasun", "Meera", "Daniel", "Yuki", "Priya", "Omar"]


async def main() -> None:
    settings = get_settings()
    restaurant = Restaurant.load(settings.restaurant_file)
    pool = await db.connect(settings.database_url)
    try:
        await db.prepare(pool, restaurant)
        service = BookingService(pool, restaurant)
        today = restaurant.service_day(restaurant.now())
        made = 0
        for offset in range(3):
            day = today + timedelta(days=offset)
            for name in random.sample(NAMES, 7):
                party = random.choice([2, 2, 3, 4, 4, 6])
                free = await service.free_slots(day, party)
                if not free:
                    continue
                try:
                    await service.create(
                        guest_name=name,
                        phone=None,
                        party_size=party,
                        starts_at=random.choice(free),
                        source="staff",
                    )
                    made += 1
                except BookingError:
                    pass
        print(f"Added {made} made-up bookings.")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
