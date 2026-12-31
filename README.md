# Tablecell

[![CI/CD](https://github.com/DevoUmair/table-cell/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/DevoUmair/table-cell/actions/workflows/ci-cd.yml)


A voice agent that books restaurant tables. A guest calls from a web page or by phone and talks to
it, and the booking appears on the staff page while they are still on the line.

![The call page during a call. The guest gives the time, the number of people and a name, and the assistant asks the next question.](docs/screenshots/call-conversation.png)

Speech recognition and the voice both run on an ordinary CPU, with open models:
[TinyASR](https://github.com/dkaraush/tinyasr) from Telegram's team hears, and
[Pocket TTS](https://github.com/kyutai-labs/pocket-tts) from Kyutai speaks. OpenAI's Whisper can do
the hearing instead, with one line in the settings. Google Gemini does the thinking, and Groq takes
over when Gemini fails.

**Contents:** [What it does](#what-it-does) · [Screenshots](#screenshots) ·
[How it works](#how-it-works) · [Run it on your computer](#run-it-on-your-computer) ·
[Deploy it](#deploy-it) · [Settings](#settings) · [Benchmark](#benchmark) · [Work on the code](#work-on-the-code) ·
[Limits](#limits)

## What it does

- Books, changes and cancels tables, and offers other times when one is full.
- Asks one question at a time, in a fixed order: date, time, people, name, phone number, allergies.
- Checks that a table is free before it asks for the name, and once more when it saves. Two guests
  can never get the same table at the same time.
- Reads every detail back, and saves only after the guest has agreed.
- Answers simple questions from a list of facts, and takes a message for everything else.
- Lets the guest interrupt, asks if they are still there, and ends calls that run too long.
- Lets guests call from a web page that shows the conversation, without an account.
- Shows the day by table on a staff page that updates by itself, behind a password.
- Names the speech, language and voice model of every call, on the call page and the staff page.
- Times every answer, and compares the models on a benchmark page.
- Limits calls per caller and per day, to protect free minutes.

## Screenshots

The guest presses one button and talks. The words appear while they are spoken, and the orb shows
whether the assistant is listening or speaking.

| 1. Start | 2. Connecting | 3. The assistant speaks |
| --- | --- | --- |
| <img src="docs/screenshots/call-start.png" width="280" alt="The call page with a large orb and the button Start call"> | <img src="docs/screenshots/call-connecting.png" width="280" alt="The same page while the call connects"> | <img src="docs/screenshots/call-speaking.png" width="280" alt="The assistant's greeting appears word by word under the orb"> |

The pictures show the real page in a test call with prepared sentences. The staff page is at
`/staff`. To see it with made-up bookings, run `uv run python scripts/seed_demo.py`.

## How it works

```mermaid
flowchart LR
    guest([Guest's browser<br>or phone]) <--> livekit[LiveKit<br>carries the call]
    livekit <--> agent
    subgraph server [Your server]
        agent[Agent<br>TinyASR or Whisper hears] --> tts[Pocket TTS<br>speaks]
        agent --> rules[Booking rules]
        rules --> db[(PostgreSQL)]
        page[Staff page] --> api[API] --> rules
    end
    agent <--> gemini[Gemini<br>main model]
    agent <-. when Gemini fails .-> groq[Groq<br>second model]
```

The language model only listens and writes down what it heard. Normal code does the rest: it picks the
next question, checks the opening hours, and saves nothing before the guest has agreed. PostgreSQL
refuses two bookings that overlap. [Why it is built this way](docs/decisions.md).

## Run it on your computer

No Docker is needed. Install [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org) 20.9
or newer, and get:

| What | Where | Free plan |
| --- | --- | --- |
| LiveKit, which carries the calls | A project at [cloud.livekit.io](https://cloud.livekit.io) | Yes |
| Gemini, the main language model | A key from [Google AI Studio](https://aistudio.google.com/apikey) | Yes |
| Groq, the second language model | A key from [console.groq.com](https://console.groq.com/keys) | Yes |
| PostgreSQL | A database at [Neon](https://neon.com), or one on your computer | Yes |

**1. Get the code and write the settings file**

```
git clone https://github.com/DevoUmair/table-cell.git
cd table-cell
uv sync --python 3.12
uv run python scripts/make_env.py        # writes .env with random passwords
```

**2. Fill in `.env`**

| Line | Value |
| --- | --- |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | From your LiveKit project |
| `LLM_API_KEY` | The Gemini key |
| `LLM_FALLBACK_API_KEY` | The Groq key |
| `DATABASE_URL` | The address of your PostgreSQL database |

**3. Start the voice.** Keep this window open. Without it, the agent is silent.

```
uvx --python 3.12 --with torch==2.14.0 --with tokenizers==0.23.2 --with huggingface-hub==1.32.0 pocket-tts@4.0.1 serve --port 8001
```

**4. Check every key and service**

```
uv run tablecall check
```

**5. Start the rest, each in its own terminal**

```
uv run tablecall api
uv run tablecall agent dev        # joins calls, and reloads when you save
```

```
cd web
npm install
npm run dev
```

On Windows, `start.bat` does steps 3 and 5 for you, and opens the page for your phone too.

**6. Open the pages**

| Page | For |
| --- | --- |
| <http://localhost:3000> | Guests: press **Start call** and talk |
| <http://localhost:3000/staff> | Staff: sign in with the `STAFF_PASSWORD` from `.env` |
| <http://localhost:3000/benchmark> | You: how fast each model answers. The same password. |

**On your phone.** Phones allow the microphone only on HTTPS, so `http://` and the address of your
computer is not enough. With the page running, start this in `web/`, and open the `https://` address
that it prints on a phone on the same Wi-Fi:

```
npm run phone
```

The phone warns about the certificate, because your computer made it. Choose **Advanced**, then
**Proceed**. Away from your Wi-Fi, forward port 3000 in the **Ports** panel of VS Code instead, and keep
it **Private**.

The first start downloads the speech models. Have about 8 GB of memory, and close heavy programs.
`uv run python scripts/seed_demo.py` fills the staff page with made-up bookings.

## Deploy it

One Ubuntu server with Docker runs everything: the web pages, the API, the agent, the voice and the
database. It needs about 4 virtual cores and 8 GB of memory, and a domain name for HTTPS. Hosts for
static pages, such as GitHub Pages, cannot run the agent.

GitHub Actions does the work. Every push to `main` runs the tests, stores the Docker images in Amazon
ECR, and starts them on the server. A version that does not start is replaced by the one before it.
[Connect AWS and GitHub once](docs/aws.md#4-deploy-from-github): your keys become secrets on GitHub, and a
small program on the server waits for new versions.

Without GitHub, build and start it on the server yourself:

```
git clone https://github.com/DevoUmair/table-cell.git tablecell && cd tablecell
sudo bash deploy/aws/setup.sh            # installs Docker; then sign out and in again
python3 scripts/make_env.py              # writes .env with random passwords
nano .env                                # the keys, SITE_ADDRESS and SECURE_COOKIES=true
docker compose up -d --build
docker compose exec api tablecall check
```

Guests then use `https://your-domain`, and staff use `https://your-domain/staff`.

- [Deploying it on a server](docs/aws.md): every step on AWS EC2, with ports, HTTPS, updates, backups
  and a list of problems and their causes
- [Connecting a phone number](docs/phone.md): real calls through LiveKit or Twilio

> [!IMPORTANT]
> Anyone can use the call page, and each call uses your LiveKit minutes and your model quota. Look at
> `MAX_BROWSER_CALLS_PER_DAY` before you share the address.

## Settings

The restaurant is described in [config/restaurant.toml](config/restaurant.toml): its name, tables,
opening hours and the facts that the agent may tell. Everything else is in `.env`, and
[.env.example](.env.example) explains every line. The ones you are most likely to change:

| Setting | At first | What it does |
| --- | --- | --- |
| `LLM_MODEL`, `LLM_BASE_URL` | Gemini 3.5 Flash-Lite | The main model. Any OpenAI-compatible service with tool calling works. |
| `LLM_FALLBACK_MODEL`, `LLM_FALLBACK_BASE_URL` | gpt-oss-120b on Groq | Takes over when the first model fails, also in the middle of a call. Empty: no second model. |
| `STT_MODEL` | `tinyasr` | What hears the guest: `tinyasr`, `whisper-tiny.en`, `whisper-base.en`, `whisper-small.en`, or `groq/whisper-large-v3-turbo`, which sends the sound of the calls to Groq. |
| `TTS_MODEL` | `pocket-tts` | The voice: `pocket-tts`, or `kokoro` with [its own server](docs/decisions.md). |
| `MAX_BROWSER_CALLS_PER_DAY` | 60 | Calls from the web page. 0 turns the page off. |
| `MAX_CALLS_PER_DAY` | 60 | Calls by phone |
| `MAX_CALLS_AT_ONCE` | 2 | More calls need a larger server |
| `MAX_CALL_MINUTES` | 6 | The agent says goodbye after this time |
| `STAFF_PHONE` | Empty | A number that takes over a phone call. Empty: the agent takes a message. |
| `STORE_TRANSCRIPTS` | false | Keeps what was said. Tell your callers if you turn it on. |

Restart the API and the agent after a change. The questions of a booking, their order and their words
are one list in [booking_flow.py](src/tablecall/agent/booking_flow.py).

## Benchmark

![The benchmark page: the models in use, the time of a full answer, and one bar for each combination of models that shows where the time goes](docs/screenshots/benchmark.png)

The page `/benchmark` shows how long a guest waits, and which part takes the time: speech recognition
(STT), the first word of the language model (TTFT), the first sound of the voice (TTFA), and the full
answer. It counts wrong words, names the models of every answer, and exports a CSV file. Real calls are
timed too, on a tab of their own. Only times and model names are stored, never what was said.

To compare models, keep the voice running and start:

```
uv run tablecall benchmark --stt tinyasr whisper-base.en
```

A recorded guest then says seven sentences to the real agent. No booking is saved. A run takes one to
two minutes for each combination and uses about ten requests of your model quota.

| Option | What it does |
| --- | --- |
| `--stt`, `--tts` | One or more values of `STT_MODEL` and `TTS_MODEL`. Without them: the ones in `.env`. |
| `--llm main fallback` | Tests the two language models apart from each other |
| `--repeat 3` | Runs everything three times, for steadier numbers |
| `--pause 20` | Waits before each sentence, for a model with a small limit per minute |

Close heavy programs first. They slow down everything that runs on your computer.

## Work on the code

The command, the Python package and the database are named `tablecall`, an earlier name.

| Folder | What is in it |
| --- | --- |
| `src/tablecall/bookings.py` | The booking rules |
| `src/tablecall/schema.sql` | The database, with the rule against double bookings |
| `src/tablecall/agent/` | The call: questions, tools, instructions, voice, limits |
| `src/tablecall/benchmark/` | The recorded guest, and the count of wrong words |
| `src/tablecall/api/` | The API behind the web pages |
| `web/` | The call page, the staff page and the benchmark page (Next.js) |
| `.github/workflows/` | The tests, the Docker images and the deployment on GitHub |
| `deploy/` | Server setup, the settings from GitHub, the voice image, and your own LiveKit and SIP servers |
| `evals/` | Checks with a real model and real speech |

### Tests

```
uv run pytest                                   # needs a local PostgreSQL, no keys
uv run python -m evals.conversations            # fourteen conversations with your real model
uv run python -m evals.speech recordings/       # word errors on your own recordings
cd web && npm run typecheck && npm test         # npm test needs Node.js 22.18 or newer
```

`pytest` uses a database named `tablecall_test`, with user and password `tablecall`. Set
`TEST_DATABASE_URL` for another one. It gets emptied.

It covers the booking rules, 20 bookings at the same moment, the API, a database that fails while
saving, and whole conversations where a scripted model makes mistakes on purpose.

### Measured so far

With real models, on 1 January 2027: Gemini 3.5 Flash-Lite with gpt-oss-120b on Groq as the second
model passed **13 of 14** typed conversations in `evals.conversations`, and never asked two questions
in one turn. Each conversation ran once. They run faster than people talk, so both free limits were
reached. That stopped the 14th conversation, which passed when it ran again alone.

On a 4-core cloud machine without a GPU, on 31 December 2026, with a synthetic voice as the caller:

| What | Result |
| --- | --- |
| Spoken call through the full Docker setup, with a scripted stand-in for the language model | Booked the right table, read out the code, hung up |
| Time from the caller's last word to the agent's first sound, stand-in model | 0.7 to 1.5 seconds over 9 answers |
| TinyASR, work per second of sound | 0.02 seconds |
| Pocket TTS, first sound | About 0.12 seconds |

A real model adds its own thinking time. TinyASR misheard "half past seven" as "3:30" and "Nimal
Perera" as "Naimo Pereira", so the read-back matters.

**TinyASR and Whisper**, with `tablecall benchmark` on a laptop with 4 cores (Intel i5-10210U), on
1 January 2027. The guest is a synthetic voice, and each round has seven sentences. Gemini 3.5
Flash-Lite and Pocket TTS did the rest.

| `STT_MODEL` | Words heard wrong | Full answer, round 1 | Full answer, round 2 |
| --- | --- | --- | --- |
| `tinyasr` | 20% | 2.1 s | 4.0 s |
| `whisper-tiny.en` | 10% | 4.4 s | 3.1 s |
| `whisper-base.en` | 3% | 3.5 s | 3.8 s |
| `groq/whisper-large-v3-turbo` | 8% | 2.7 s | 2.9 s |

The wrong words were the same in both rounds. The times were not: other programs used the computer
too, and Gemini needed between 0.6 and 4 seconds for its first word. That moves the full answer more
than the choice of speech recognition does.

**Choose a capable model.** Qwen3 4B, a small model that runs on a laptop, often forgot to use the
tools and passed 4 of 10 conversations. When it failed, it saved nothing wrong. Run
`evals.conversations` with your own keys before you trust a model with guests.

## Limits

- English only. TinyASR has other languages, but the voice and the instructions are English.
- Names and numbers are the weakest point of the speech recognition.
- The restaurant is made up. There is no text message or email after a booking.
- A caller's number can be faked, so it is not strong proof of who is calling.
- Free model plans are small. On 1 January 2027, Gemini 3.5 Flash-Lite stopped at 15 requests a
  minute, which is enough for one call at a time. gpt-oss-120b on Groq stopped at 10 requests and
  8,000 tokens a minute, which is about four answers, and at 100 requests a day.

## Credits

[LiveKit Agents](https://github.com/livekit/agents) (Apache 2.0),
[livekit-plugins-tinyasr](https://github.com/jaffarjawed/livekit-plugins-tinyasr) (MIT), TinyASR
(Apache 2.0), [Whisper](https://github.com/openai/whisper) and
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT), Pocket TTS (code MIT, model CC BY
4.0). The voice is "alba", acted by Alba MacKenna, from
[Kyutai's voices](https://huggingface.co/kyutai/tts-voices) (CC BY 4.0). The recorded guest of the
benchmark was made with Pocket TTS and Kyutai's donated voice "marius".

The code of this project is under the [MIT license](LICENSE).
