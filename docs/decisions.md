# Why it is built this way

**The model never decides whether a table is free.** It can only call tools. The tools check the
rules, and PostgreSQL refuses two bookings that overlap on one table, even when two calls save at
the same moment. See `no_double_booking` in [schema.sql](../src/tablecall/schema.sql).

**A free table is checked three times.** First as soon as the date, time and people are known, then
after every further answer, and last while saving. If someone else takes the table in between, the
guest hears the nearest free times and keeps all other details.

**An order works like a booking.** The model writes down the dishes with `note_order`, and
[order_flow.py](../src/tablecall/agent/order_flow.py) asks for what is missing: dishes, pickup or
delivery, address, name, phone number, allergies. Then it reads everything back with the
total, and only `confirm` saves.

**Prices never come from the model.** It names a dish and a size. [menu.py](../src/tablecall/menu.py)
finds the dish, also when it was misheard a little, and [orders.py](../src/tablecall/orders.py) adds up
the bill. A dish that is not on the menu or is sold out stops the order before the total is read out.

**First the branch.** Hours, tables and sold-out dishes differ between the branches. Before the guest
has chosen one, the instructions of the model hold no menu, no prices and no hours, so it cannot answer
for the wrong branch. After that they hold this branch only. See
[prompt.py](../src/tablecall/agent/prompt.py). The first instructions are also less than half as long.
Asking about an order or a booking that exists needs no branch: the code of the order knows it.

**A delivery can move to another branch.** Every branch lists the towns that it delivers to. If a guest
chose Kandy and lives in Colombo, the agent says that the Colombo branch takes the order. A guest outside
all towns hears that, and can collect the order instead.

**The agent decides what the page shows, and code reads the menu out.** The tool `show_menu` in
[front_desk.py](../src/tablecall/agent/front_desk.py) puts the menu on the page and speaks the names of
all dishes, about 40 seconds. A guest can talk over it. One part of the menu, such as the desserts, is
read with prices. The model does not write this list, so it cannot invent a dish. The page gets three
values from the agent: the branch, the ticket, and the card to show. A tap sends the same words that the
guest could say, so there is only one way to order.

**A guest can change an order only while it is new.** Once the staff press Accept, the food is being
made, and the agent offers to take a message. A changed order keeps its code.

**The menu is a file, and "sold out" is in the database.** Prices change seldom, and a file can be
checked and undone. A dish runs out in the middle of an evening, so that is a switch on the staff page.

**The code asks the questions of a new booking.** The model only writes down what it heard, with
`note_details`. [booking_flow.py](../src/tablecall/agent/booking_flow.py) then picks the next question:
branch, date, time, people, name, phone number, allergies. A closed day or a full time is noticed before the
name is asked. The order and the words are one list in that file. The questions are fixed words, so
they also use up less of a model quota. The number is not asked for when the call shows it.

**One question, then silence.** In a test call on 1 January 2027 the model asked for everything in
one breath, answered itself and hung up. Its instructions already said "one question at a time".
[one_question.py](../src/tablecall/agent/one_question.py) now ends its turn at the first question,
and `end_call` works only after the caller has said goodbye or that they need nothing more.

**Two steps to save anything.** The first step prepares and `confirm` saves. The code refuses
`confirm` until the guest has spoken after the details were prepared, so the model cannot agree with
itself. It also refuses when the guest's answer was a "no". Changing and cancelling work the same way.

**A failed save is never called a booking.** If the database does not answer, the guest hears that
nothing was saved and is asked whether to try again. The second try first looks whether the first one
got through, so it does not make a second booking.

**A second booking at the same time is pointed out.** The guest hears it if the call shows their
number, or if they made the first one in the same call. A number that was only said proves nothing, so
telling them would tell anyone about someone else's booking. The staff see a remark in the notes
instead.

**Guests call from `/`, staff sign in at `/staff`.** The call page needs no password, so anyone can
use up your LiveKit minutes and your model quota with it. `MAX_BROWSER_CALLS_PER_DAY` limits that,
and 0 turns the page off. There are also at most 20 new calls in 10 minutes. Both are counted for
everyone together, so one person can use up the calls of the others.

**A caller can only touch their own bookings.** They are found by the number of the call, or by a
six-digit code with three tries. A phone number can be faked, so this protects a dinner table, not
something more valuable.

**TinyASR hears, on the CPU.** It needs no key and no GPU, and no sound goes to a speech service. It
makes mistakes, above all with names and numbers, which is why every detail is read back.

**Whisper is one line away.** `STT_MODEL=whisper-base.en` made far fewer mistakes in the benchmark, also
on the CPU. TinyASR listens while the guest talks, but Whisper needs a finished sentence and starts after
the pause, so the guest waits longer. Whisper at Groq is quicker, but the sound of the calls
leaves your server.

**Benchmark runs use the same session as real calls.** Both are built by `build_session` in
[worker.py](../src/tablecall/agent/worker.py), so the numbers belong to what a guest gets. Only the
recorded guest, the loudspeaker and the saving of bookings are replaced. An answer keeps its times and
model names in the table `turns`, and nothing that was said.

**A pause ends the guest's turn.** After about 1.15 seconds of silence the agent answers. TinyASR can
decide this itself, but in test calls it waited 3 seconds after half of the short answers. If guests
get cut off, raise `min_delay` in [worker.py](../src/tablecall/agent/worker.py).

**Pocket TTS speaks, as its own server.** One copy of the model serves every call. The link to
LiveKit is [pocket_tts.py](../src/tablecall/agent/pocket_tts.py), about 100 lines. The versions of
`tokenizers` and `huggingface-hub` are fixed in its Dockerfile, because Pocket TTS 4.0.1 does not start with
tokenizers 1.0.

**The voice uses its small model.** Speech that is made more slowly than it is spoken has gaps. On a
laptop on battery, the standard English model needed 1.1 to 1.4 seconds for one second of speech. The
small one, `english_7m_2026-10`, needed 0.3 to 0.8 seconds. But it reads digits badly: in a test, 6 of 8
prices such as "4,550" were wrong, and all 4 written as words were right. So `spell_numbers` in
[speech.py](../src/tablecall/speech.py) writes large numbers as words for the voice. The guest still
sees digits on the page.

**Speech recognition knows the menu.** TinyASR and Whisper get the names of the branches, the towns and
the dishes before a call. Without them, "Peradeniya" became "Perenia".

**Kokoro is the second choice.** Run [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI), set
`TTS_MODEL=kokoro` and `KOKORO_URL`, and restart the agent.

**Gemini thinks, and two services stand by.** Gemini 3.5 Flash-Lite is the main model. When it fails or
its quota is used up, OpenRouter takes over, and then gpt-oss-120b on Groq, also in the middle of a call.
This gateway runs inside the agent, so there is no extra server that can fail or that slows an answer
down. The order is `SERVICES` in [settings.py](../src/tablecall/settings.py).
[chat_model.py](../src/tablecall/agent/chat_model.py) handles what Gemini needs for that. It was the
other way round at first, but Groq's free plan stops at 8,000 tokens a minute, which one talkative
call uses up. With the menu in the instructions, that is about two answers. That is why Groq comes last.
All of them are settings: any OpenAI-compatible service with tool calling works.

**The model on OpenRouter is Nemotron 3 Ultra, and it does not think first.** The smaller Nemotron 3.5
Lightning needed 5 seconds with thinking and 1.0 to 1.4 without. But it asked back when it should have
used a tool, and filled in what nobody said, such as "pickup". Ultra did neither in the same tests. It
began to answer after 2.4 seconds with the full instructions, and that was measured only once.

**Each model has spare ones.** On 1 January 2027 both free daily limits were used up by the morning, and every
call ended with "technical problem". Free limits at Gemini and Groq count for each model apart, so other models
of the same two services now take over, with the same keys. At OpenRouter all free models share one limit,
so it has no spare ones. See `SPARE_MODELS` in
[settings.py](../src/tablecall/settings.py). A used-up limit is one line in the log.

**One failure does not end a call.** Most limits are for one minute. When no model answers, the agent
asks the guest to say it again, and hangs up only when that fails twice in a row.

**Tools do not use a strict schema.** A strict one demands every detail in every call, but the model
leaves out what the caller has not said. Groq then refused the whole answer.

**The model does not start on an answer early.** LiveKit can begin before the guest has finished,
which is faster, but it uses up a free quota sooner. It is one line in
[worker.py](../src/tablecall/agent/worker.py).

**Caddy instead of Nginx.** It gets and renews the HTTPS certificate without extra steps.

**What is stored.** Name, phone number, booking and the result of each call. No sound is recorded.
Transcripts are off unless you turn them on, and then callers should be told.
