# Why it is built this way

**The model never decides whether a table is free.** It can only call tools. The tools check the
rules, and PostgreSQL refuses two bookings that overlap on one table, even when two calls save at
the same moment. See `no_double_booking` in [schema.sql](../src/tablecall/schema.sql).

**A free table is checked three times.** First as soon as the date, time and people are known, then
after every further answer, and last while saving. If someone else takes the table in between, the
guest hears the nearest free times and keeps all other details.

**The code asks the questions of a new booking.** The model only writes down what it heard, with
`note_details`. [booking_flow.py](../src/tablecall/agent/booking_flow.py) then picks the next question:
date, time, people, name, phone number, allergies. A closed day or a full time is noticed before the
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

**Kokoro is the second choice.** Run [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI), set
`TTS_MODEL=kokoro` and `KOKORO_URL`, and restart the agent.

**Gemini thinks, and Groq stands by.** Gemini 3.5 Flash-Lite is the main model. When it fails or its
quota is used up, gpt-oss-120b on Groq takes over, also in the middle of a call.
[chat_model.py](../src/tablecall/agent/chat_model.py) handles what Gemini needs for that. It was the
other way round at first, but Groq's free plan stops at 8,000 tokens a minute, which one talkative
call uses up. Both are settings: any OpenAI-compatible service with tool calling works.

**Tools do not use a strict schema.** A strict one demands every detail in every call, but the model
leaves out what the caller has not said. Groq then refused the whole answer.

**The model does not start on an answer early.** LiveKit can begin before the guest has finished,
which is faster, but it uses up a free quota sooner. It is one line in
[worker.py](../src/tablecall/agent/worker.py).

**Caddy instead of Nginx.** It gets and renews the HTTPS certificate without extra steps.

**What is stored.** Name, phone number, booking and the result of each call. No sound is recorded.
Transcripts are off unless you turn them on, and then callers should be told.
