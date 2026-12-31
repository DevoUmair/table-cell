"""Whole conversations in text: the guest's words go in, tools run, bookings appear."""

from __future__ import annotations

import asyncio

import pytest
from livekit.agents import AgentSession
from livekit.agents.testing import fake_job_context

from tablecall.agent.booking_agent import BookingAgent
from tablecall.agent.booking_flow import QUESTIONS
from tablecall.agent.prompt import instructions
from tablecall.agent.state import CallState

from .scripted_llm import Call, RunOn, ScriptedLLM

CALLER = "+94771234567"
DETAILS = {
    "guest_name": "Nimal",
    "day": "2027-01-02",
    "at": "19:30",
    "party_size": 4,
    "notes": "window seat",
}


class Conversation:
    def __init__(self, session: AgentSession, model: ScriptedLLM, state: CallState) -> None:
        self.session, self.model, self.state = session, model, state
        self.heard = ""  # What the agent said after the guest's last words.
        self.closed = asyncio.Event()
        session.on("close", lambda _event: self.closed.set())

    @property
    def hung_up(self) -> bool:
        return self.closed.is_set()

    async def guest(self, words: str, *script: str | Call | RunOn) -> list[str]:
        """Say something, let the model follow its script, and return what the tools said."""
        self.model.script.extend(script)
        result = await self.session.run(user_input=words)
        assert not self.model.script, "the agent did not use the whole script"
        self.heard = " | ".join(
            event.item.text_content or ""
            for event in result.events
            if event.type == "message" and event.item.role == "assistant"
        )
        return [
            event.item.output for event in result.events if event.type == "function_call_output"
        ]


@pytest.fixture
async def call(service, log):
    """Starts a call. `await call(None)` is a caller who hides their number."""
    sessions = []

    async def start(caller_phone: str | None = CALLER, channel="phone") -> Conversation:
        state = CallState(
            call_id=f"call-{len(sessions)}",
            channel=channel,
            caller_phone=caller_phone,
            bookings=service,
            log=log,
        )
        await log.start(state.call_id, caller_phone=caller_phone, channel=channel)
        await state.recognise_caller()
        model = ScriptedLLM()
        session = AgentSession(llm=model, userdata=state)
        sessions.append(session)
        await session.start(BookingAgent(state))
        return Conversation(session, model, state)

    yield start
    for session in sessions:
        await session.aclose()


async def saved(pool) -> int:
    return await pool.fetchval("SELECT count(*) FROM bookings WHERE status = 'confirmed'")


async def test_booking_a_table(call, pool, service, at):
    talk = await call()
    [ready] = await talk.guest(
        "A table for four tomorrow at half past seven, Nimal",
        Call("note_details", **DETAILS),
    )
    assert "NOT saved" in ready
    assert talk.heard == (
        "Let me read that back: a table for 4 people on Saturday, 2 January at 7:30 PM, "
        "under the name Nimal, with the note: window seat. Is that right?"
    )
    assert await saved(pool) == 0

    await talk.guest("Yes please", Call("confirm"))
    [booking] = await service.upcoming_for_phone(CALLER)
    assert (booking.guest_name, booking.party_size, booking.starts_at) == (
        "Nimal",
        4,
        at(2, 19, 30),
    )
    assert (booking.source, booking.call_id) == ("phone", "call-0")
    code = ", ".join(booking.code)
    assert talk.heard == (
        f"Your table is booked. Your booking code is {code}. "
        "Is there anything else I can help you with?"
    )
    assert talk.state.outcome == "booked"


async def test_the_model_cannot_confirm_before_the_guest_has_answered(call, pool, service, at):
    """The most dangerous mistake a model can make here, stopped by code."""
    talk = await call()
    await talk.guest(
        "Table for four tomorrow 7:30, Nimal",
        RunOn(Call("note_details", **DETAILS), Call("confirm")),
        "Is that right?",
    )
    assert await saved(pool) == 0

    booking = await service.create(
        guest_name="Nimal", phone=CALLER, party_size=2, starts_at=at(2, 19), source="staff"
    )
    *_, refused = await talk.guest(
        "Cancel my other booking",
        Call("find_booking"),
        Call("start_cancel", code=booking.code),
        Call("confirm"),
        "Shall I cancel it?",
    )
    assert "has not answered yet" in refused
    assert await saved(pool) == 1


async def test_confirming_twice_books_once(call, pool):
    talk = await call()
    await talk.guest("Book it", Call("note_details", **DETAILS))
    await talk.guest("Yes", Call("confirm"))
    [again] = await talk.guest("Yes", Call("confirm"), "It is already booked.")
    assert "Nothing is waiting" in again
    assert await saved(pool) == 1


async def test_a_correction_replaces_the_first_details(call, service):
    talk = await call()
    await talk.guest("Book it", Call("note_details", **DETAILS))
    await talk.guest("No, five", Call("note_details", party_size=5))
    assert "a table for 5 people on Saturday, 2 January at 7:30 PM" in talk.heard
    await talk.guest("Yes", Call("confirm"))
    [booking] = await service.upcoming_for_phone(CALLER)
    assert booking.party_size == 5


async def test_the_table_goes_to_someone_else_before_the_guest_agrees(call, service, pool, at):
    talk = await call()
    big = DETAILS | {"party_size": 8}
    await talk.guest("For eight", Call("note_details", **big))
    await service.create(
        guest_name="Other", phone=None, party_size=8, starts_at=at(2, 19), source="staff"
    )
    [answer] = await talk.guest("Yes", Call("confirm"), "Sorry, it is full now.")
    assert "No table is free" in answer and "8:30 PM" in answer
    assert await saved(pool) == 1 and talk.state.outcome == "no_action"


async def test_rules_reach_the_model_as_words(call):
    talk = await call()
    wrong, large, _ = await talk.guest(
        "Monday",
        Call("note_details", day="next Monday"),
        Call("note_details", party_size=14),
        Call("note_details", day="2027-01-04"),
    )
    assert "YYYY-MM-DD" in wrong and "staff need to call" in large
    assert talk.heard == (
        "Sorry. We are closed on Monday, 4 January. What date would you like to come?"
    )


async def test_free_times_are_given_as_ranges(call, service, at):
    await service.create(
        guest_name="Other", phone=None, party_size=8, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    [answer] = await talk.guest(
        "Saturday for seven?", Call("check_tables", day="2027-01-02", party_size=7), "What time?"
    )
    assert "12 noon to 5:30 PM, 8:30 PM to 10 PM" in answer


async def test_changing_and_cancelling(call, service, at):
    booking = await service.create(
        guest_name="Nimal", phone=CALLER, party_size=2, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    [found, _] = await talk.guest(
        "Move my booking to eight",
        Call("find_booking"),
        Call("start_change", code=booking.code, day="2027-01-02", at="20:00", party_size=2),
        "From 7 to 8 PM?",
    )
    assert booking.code in found
    await talk.guest("Yes", Call("confirm"))
    assert "2 people on Saturday, 2 January at 8 PM" in talk.heard
    assert (await service.upcoming_for_code(booking.code)).starts_at == at(2, 20)

    await talk.guest("Cancel it", Call("start_cancel", code=booking.code), "Cancel it?")
    assert await service.upcoming_for_code(booking.code)
    await talk.guest("Yes", Call("confirm"))
    assert await service.upcoming_for_code(booking.code) is None
    assert talk.state.outcome == "cancelled"


async def test_the_callers_own_bookings_are_known_from_the_start(call, service, at):
    mine = await service.create(
        guest_name="Nimal", phone=CALLER, party_size=2, starts_at=at(2, 19), source="staff"
    )
    other = await service.create(
        guest_name="Other", phone="+94779999999", party_size=2, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    text = BookingAgent(talk.state).instructions
    assert mine.code in text and other.code not in text
    await talk.guest("Cancel my booking", Call("start_cancel", code=mine.code), "Cancel it?")
    await talk.guest("Yes", Call("confirm"))
    assert await service.upcoming_for_code(mine.code) is None


async def test_a_caller_cannot_touch_someone_elses_booking(call, service, at):
    booking = await service.create(
        guest_name="Other", phone="+94779999999", party_size=2, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    not_mine, refused = await talk.guest(
        "Cancel the booking for Other",
        Call("find_booking"),
        Call("start_cancel", code=booking.code),
        "What is the code?",
    )
    assert "Nothing found" in not_mine and "find_booking first" in refused


async def test_codes_cannot_be_guessed(call, service, at):
    booking = await service.create(
        guest_name="Other", phone=None, party_size=2, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    for _ in range(3):
        await talk.guest("Try", Call("find_booking", code="111"), "Again?")
    [answer] = await talk.guest("Try", Call("find_booking", code=booking.code), "Sorry.")
    assert "Too many wrong codes" in answer


async def test_a_hidden_number_must_be_asked_for(call, service):
    talk = await call(None)
    await talk.guest("Book", Call("note_details", **DETAILS))
    assert talk.heard.endswith(QUESTIONS["phone"])
    await talk.guest("One two", Call("note_details", phone="12"))
    assert talk.heard == f"Sorry, I did not get the whole number. {QUESTIONS['phone']}"
    await talk.guest("077 123 4567", Call("note_details", phone="077 123 4567"))
    # The guest hears the number, because digits are easy to mishear.
    assert "phone number 0, 7, 7, 1, 2, 3, 4, 5, 6, 7, with" in talk.heard
    await talk.guest("Yes", Call("confirm"))
    assert await service.upcoming_for_phone(CALLER)


async def test_the_questions_come_one_at_a_time_and_in_order(call, service):
    """A test call from the browser has no number, so every question is asked."""
    talk = await call(None, channel="browser")
    answers = [
        ("I need a table", {}, "What date would you like to come?"),
        ("Tomorrow", {"day": "2027-01-02"}, "Saturday, 2 January. What time would you like?"),
        ("Half past seven", {"at": "19:30"}, "7:30 PM. How many people will be coming?"),
        ("Four", {"party_size": 4}, f"4 people. {QUESTIONS['guest_name']}"),
        ("Nimal", {"guest_name": "Nimal"}, QUESTIONS["phone"]),
        ("077 123 4567", {"phone": "0771234567"}, QUESTIONS["notes"]),
    ]
    for words, details, question in answers:
        await talk.guest(words, Call("note_details", **details))
        assert talk.heard == question
    await talk.guest("A nut allergy", Call("note_details", notes="nut allergy"))
    assert "with the note: nut allergy. Is that right?" in talk.heard
    await talk.guest("Yes", Call("confirm"))
    [booking] = await service.upcoming_for_phone(CALLER)
    assert (booking.party_size, booking.notes, booking.source) == (4, "nut allergy", "browser")
    assert talk.state.draft is None


async def test_the_model_cannot_answer_a_question_for_the_guest(call):
    """Models fill gaps with words such as "none" and "unknown"."""
    talk = await call(None)
    await talk.guest(
        "Tomorrow at 7:30 for four",
        Call("note_details", **DETAILS | {"guest_name": "unknown", "notes": "none"}, phone="none"),
    )
    assert talk.heard.endswith(QUESTIONS["guest_name"])
    await talk.guest("Nimal, 077 123 4567", Call("note_details", guest_name="Nimal", phone=CALLER))
    assert talk.heard == QUESTIONS["notes"]
    await talk.guest("No", Call("note_details", notes="none"))
    assert "under the name Nimal" in talk.heard and "note" not in talk.heard


async def test_a_question_from_the_guest_is_answered_before_the_next_one(call):
    talk = await call()
    await talk.guest(
        "Tomorrow, and is there parking?",
        Call("note_details", day="2027-01-02", side_answer="Yes, it is free. What time suits you?"),
    )
    assert talk.heard == f"Yes, it is free. Saturday, 2 January. {QUESTIONS['at']}"


async def test_a_full_time_is_noticed_before_the_name_is_asked(call, service, at):
    await service.create(
        guest_name="Other", phone=None, party_size=8, starts_at=at(2, 19), source="staff"
    )
    talk = await call()
    await talk.guest(
        "Tomorrow at seven for eight",
        Call("note_details", day="2027-01-02", at="19:00", party_size=8),
    )
    assert "No table is free at that time" in talk.heard and "8:30 PM" in talk.heard
    assert talk.heard.endswith(QUESTIONS["at"])
    await talk.guest("8:30 then", Call("note_details", at="20:30"))
    assert talk.heard == f"8:30 PM. {QUESTIONS['guest_name']}"


# What the model really said in a test call on 1 January 2027, without waiting for an answer.
RUNAWAY = (
    "What time would you like the reservation for?", "And how many people will be in your party?",
    "May I have the name for the booking, please?", "We need to wait for user input.", "...",
    "I\u2019m here whenever you\u2019re ready with the details.", "...", "Goodbye.",
)  # fmt: skip


async def test_a_model_that_talks_to_itself_is_stopped_at_its_first_question(call):
    talk = await call()
    outputs = await talk.guest("Can you book tomorrow for me?", RunOn(*RUNAWAY, Call("end_call")))
    assert talk.heard == "What time would you like the reservation for?"
    assert outputs == [] and not talk.hung_up


async def test_the_agent_does_not_hang_up_in_the_middle_of_a_booking(call):
    talk = await call()
    await talk.guest("A table", Call("note_details", day="2027-01-02"))
    await talk.guest("Can you book it for me?", RunOn("Goodbye.", Call("end_call")))
    assert talk.heard.endswith("Would you like to go on with the booking, or stop here?")
    assert not talk.hung_up


async def test_the_agent_hangs_up_when_the_guest_is_finished(call):
    for words in (["Thanks, that\u2019s all."], ["Hmm", "No"]):
        talk = await call()
        with fake_job_context():
            for number, said in enumerate(words, 1):
                last = number == len(words)
                await talk.guest(said, Call("end_call"), *(["Goodbye."] if last else []))
                if not last:
                    assert "anything else" in talk.heard and not talk.hung_up
            assert talk.heard == "Goodbye."
            await asyncio.wait_for(talk.closed.wait(), 5)


async def test_leaving_a_message(call, log):
    talk = await call()
    await talk.guest(
        "I want to complain",
        Call("leave_message", guest_name="Nimal", message="The soup was cold", phone="this number"),
        "They will call you.",
    )
    [message] = await log.messages()
    assert (message.body, message.phone) == ("The soup was cold", CALLER)
    assert talk.state.outcome == "message"


def test_the_prompt_gives_the_model_the_calendar(restaurant):
    text = instructions(restaurant, restaurant.now(), caller_phone=None, can_transfer=False)
    assert "Saturday, 2 January (tomorrow): 2027-01-02" in text
    assert "Monday, 4 January: 2027-01-04, closed" in text
    assert "leave_message" in text and "transfer_to_staff" not in text
    assert "number is hidden" in text and CALLER not in text
