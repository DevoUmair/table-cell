import asyncio
from datetime import timedelta

import asyncpg
import pytest

from tablecall.bookings import BookingError, NoTableError, normalise_phone


async def book(service, starts_at, party_size=2, name="Nimal", phone="+94771234567"):
    return await service.create(
        guest_name=name, phone=phone, party_size=party_size, starts_at=starts_at, source="staff"
    )


async def test_takes_the_smallest_table_that_fits(service, at):
    assert (await book(service, at(2, 19), 2)).table_name == "T1"
    assert (await book(service, at(2, 19), 3)).table_name == "T3"
    assert (await book(service, at(2, 19), 7)).table_name == "T6"


async def test_a_full_time_offers_the_nearest_free_times(service, at):
    await book(service, at(2, 19), 8)
    with pytest.raises(NoTableError) as error:
        await book(service, at(2, 19), 7)
    # The only table for seven is taken from 19:00 to 20:30.
    assert error.value.alternatives == [at(2, 17, 15), at(2, 17, 30), at(2, 20, 30)]


async def test_a_table_can_be_booked_again_when_the_first_guests_leave(service, at):
    await book(service, at(2, 19), 8)
    assert (await book(service, at(2, 20, 30), 8)).table_name == "T6"


async def test_many_calls_at_the_same_moment_never_share_a_table(service, pool, at):
    """Six tables seat two or more, so exactly six of 20 calls can win."""
    results = await asyncio.gather(
        *(book(service, at(2, 19), 2, name=f"Guest {n}") for n in range(20)),
        return_exceptions=True,
    )
    won = [result for result in results if not isinstance(result, Exception)]
    lost = [result for result in results if isinstance(result, Exception)]
    assert len({booking.table_name for booking in won}) == len(won) == 6
    assert all(isinstance(error, NoTableError) for error in lost)


async def test_the_database_itself_refuses_a_double_booking(service, pool, at):
    booking = await book(service, at(2, 19), 8)
    with pytest.raises(asyncpg.ExclusionViolationError):
        await pool.execute(
            """
            INSERT INTO bookings (code, table_name, guest_name, party_size, starts_at, ends_at,
                                  source)
            VALUES ('1', $1, 'X', 2, $2, $3, 'staff')
            """,
            booking.table_name,
            booking.starts_at + timedelta(minutes=30),
            booking.ends_at + timedelta(minutes=30),
        )


@pytest.mark.parametrize(
    ("day", "hour", "minute", "party", "words"),
    [
        (1, 9, 0, 2, "already passed"),
        (1, 10, 15, 2, "30 minutes' notice"),
        (4, 19, 0, 2, "closed on Monday"),
        (2, 11, 0, 2, "first booking is at 12 noon"),
        (2, 22, 15, 2, "last is at 10 PM"),
        (2, 19, 10, 2, "every 15 minutes"),
        (2, 19, 0, 9, "largest table seats 8"),
        (2, 19, 0, 0, "at least one person"),
    ],
)
async def test_rules(service, at, day, hour, minute, party, words):
    with pytest.raises(BookingError, match=words):
        await book(service, at(day, hour, minute), party)


async def test_too_far_ahead(service, at):
    with pytest.raises(BookingError, match="60 days"):
        await book(service, at(2, 19) + timedelta(days=70))


async def test_changing_keeps_the_code_and_frees_the_old_time(service, at):
    booking = await book(service, at(2, 19), 8)
    changed = await service.change(booking.id, starts_at=at(2, 20), party_size=6)
    # 20:00 overlaps the old time of the same booking, which must not count against it.
    assert (changed.code, changed.starts_at, changed.table_name) == (booking.code, at(2, 20), "T6")
    assert (await book(service, at(2, 18, 30), 8)).table_name == "T6"


async def test_a_change_that_does_not_fit_leaves_the_booking_alone(service, at):
    await book(service, at(3, 19), 8)
    booking = await book(service, at(2, 19), 8)
    with pytest.raises(NoTableError):
        await service.change(booking.id, starts_at=at(3, 19), party_size=8)
    assert (await service.upcoming_for_code(booking.code)).starts_at == at(2, 19)


async def test_cancelling_frees_the_table_once(service, at):
    booking = await book(service, at(2, 19), 8)
    assert (await service.cancel(booking.id)).status == "cancelled"
    assert (await book(service, at(2, 19), 8)).table_name == "T6"
    with pytest.raises(BookingError, match="already cancelled"):
        await service.cancel(booking.id)


async def test_finding_by_phone_or_code(service, at):
    mine = await book(service, at(2, 19), phone="077 123 4567")
    await book(service, at(2, 19), phone="+94779999999")
    assert [found.id for found in await service.upcoming_for_phone("+94771234567")] == [mine.id]
    spoken = " ".join(mine.code)
    assert (await service.upcoming_for_code(spoken)).id == mine.id
    assert await service.upcoming_for_code("12") is None


async def test_free_times_today_start_after_the_notice(service, restaurant, at):
    free = await service.free_slots(restaurant.now().date(), 2)
    assert free[0] == at(1, 12)


async def test_a_table_taken_out_of_the_config_is_not_offered(service, pool, at):
    await pool.execute("UPDATE dining_tables SET active = false WHERE seats = 8")
    with pytest.raises(NoTableError):
        await book(service, at(2, 19), 8)


async def test_names_are_cleaned(service, at):
    booking = await book(service, at(2, 19), name="  Nimal\n\tPerera " + "x" * 200)
    assert booking.guest_name.startswith("Nimal Perera") and len(booking.guest_name) == 80
    with pytest.raises(BookingError, match="name"):
        await book(service, at(2, 19), name=" \n ")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("077 123 4567", "+94771234567"),
        ("+971 50 123 4567", "+971501234567"),
        ("12", None),
        ("anonymous", None),
        (None, None),
    ],
)
def test_phone_numbers(raw, clean):
    assert normalise_phone(raw, "LK") == clean


async def test_call_limits(log, pool):
    for number in range(3):
        await log.start(f"c{number}", caller_phone="+94771234567", channel="phone")
    await log.start("browser", caller_phone=None, channel="browser")
    assert not await log.over_limit("+94771234567", channel="phone", per_caller=3, in_total=10)
    assert await log.over_limit("+94771234567", channel="phone", per_caller=2, in_total=10)
    assert not await log.over_limit("+94770000000", channel="phone", per_caller=2, in_total=10)
    assert await log.over_limit("+94770000000", channel="phone", per_caller=9, in_total=2)
