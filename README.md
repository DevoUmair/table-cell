# Tablecell

[![CI/CD](https://github.com/DevoUmair/table-cell/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/DevoUmair/table-cell/actions/workflows/ci-cd.yml)


A voice agent for a restaurant with several branches. Guests call from a web page or by phone to book
a table, order food, or ask where their order is. The staff work with the same bookings and orders on
a point of sale (POS) page, and see new ones while the guest is still on the line.

![The call page during a call. The guest asked what food there is and chose Kandy. The agent reads out the dishes, and the menu of Kandy stands next to the talk, with a button on every price.](docs/screenshots/call-menu.png)

Speech recognition and the voice both run on an ordinary CPU, with open models:
[TinyASR](https://github.com/dkaraush/tinyasr) from Telegram's team hears, and
[Pocket TTS](https://github.com/kyutai-labs/pocket-tts) from Kyutai speaks. OpenAI's Whisper can do
the hearing instead, with one line in the settings. Google Gemini does the thinking. When it fails or
its limit is used up, OpenRouter takes over, and after that Groq.

**Contents:** [What it does](#what-it-does) · [Screenshots](#screenshots) ·
[How it works](#how-it-works) · [Run it on your computer](#run-it-on-your-computer) ·
[Deploy it](#deploy-it) · [Settings](#settings) · [Benchmark](#benchmark) · [Work on the code](#work-on-the-code) ·
[Limits](#limits)

## What it does

**For guests, by voice**

| They can | Such as |
| --- | --- |
| Book, change or cancel a table | "A table for four in Kandy, tomorrow at half past seven." |
| Hear and see the menu | "What food do you have?" "Which desserts are there?" |
| Order for pickup or delivery | "Two large chicken kottu, less spicy, to 14 Temple Road, Peradeniya." |
| Change or cancel an order | "Please add a Ceylon tea." This works until the kitchen starts on it. |
| Ask about an order or a booking | "Where is my order?" |
| Ask about the restaurant | "Which branches do you have?" "Is there parking in Galle?" "What is vegan?" "Do you deliver to Nugegoda?" |
| Leave a message | For everything that the agent does not know or may not decide |

**First the branch.** The agent asks for it before it says anything about food, prices, hours or
tables, and from then on it talks about that branch only. A guest can go to another branch at any time.

The agent asks one question at a time and reads everything back. Nothing is saved before the guest
says yes.

**The call page helps.** It shows what fits the talk: the branches with today's hours, the menu with
what is sold out, and the booking or the order as a ticket that fills in. A tap on a branch or on a
price does the same as saying it. A phone call needs no screen: the agent reads the menu out too.

**For the staff, at `/staff`**

| Tab | What it is for |
| --- | --- |
| Orders | The kitchen board: new, in the kitchen, ready, with the guest. Takes cash and card payments. |
| New order | The register, for the counter, the phone and the tables. It knows returning guests by their number. |
| Tables | The bookings of a day, with the open bill of each table |
| Customers | Name, phone number, address, notes, and all bookings and orders |
| Menu | Marks a dish as sold out. The agent stops selling it at once. |
| Sales | The day by payment, by kind of order and by dish |
| Calls | Every call, and the messages that guests left |

Each branch has its own orders, tables and sales. New orders appear by themselves, with a sound.

**Behind it**

- Two guests can never get the same table at the same time. The database refuses it.
- Prices and totals come from the menu file, never from the language model.
- Every answer is timed, and a [benchmark page](#benchmark) compares the models.
- Calls are limited per caller and per day, to protect free minutes.

## Screenshots

| The call page | On a phone, after the guest said yes |
| --- | --- |
| <img src="docs/screenshots/call-start.png" width="560" alt="The call page with a large orb, the button Start call and the button See the menu"> | <img src="docs/screenshots/call-phone.png" width="220" alt="The call page on a phone, with the saved order, its code and the total"> |

The order is read back before it is saved:

![The call page during a call, with the order on a ticket next to the talk: the dishes, the total, the branch and the name](docs/screenshots/call-conversation.png)

The orders of a branch, from new to finished:

![The staff page with four columns of order tickets: new, in the kitchen, ready, and with the guest](docs/screenshots/staff-orders.png)

The register. The phone number has filled in the name, the address and a note about the guest:

![The register with the dishes on the left and the order, the guest and the total on the right](docs/screenshots/staff-register.png)

The sales of a day:

![The sales page with the total of the day, the payments, and the dishes sold](docs/screenshots/staff-sales.png)

The pictures show the real pages with made-up data, and a test call with prepared sentences. For
made-up guests, bookings and orders in your own database, run `uv run python scripts/seed_demo.py`.

## How it works

```mermaid
flowchart LR
    guest([Guest's browser<br>or phone]) <--> livekit[LiveKit<br>carries the call]
    livekit <--> agent
    subgraph server [Your server]
        agent[Agent<br>TinyASR or Whisper hears] --> tts[Pocket TTS<br>speaks]
        agent --> rules[Rules for<br>bookings and orders]
        rules --> db[(PostgreSQL)]
        page[Staff page] --> api[API] --> rules
    end
    agent <--> gemini[1. Gemini<br>main model and two spare ones]
    agent <-. when Gemini fails .-> router[2. OpenRouter<br>optional]
    agent <-. when both fail .-> groq[3. Groq<br>last model and a spare one]
```

The language model only listens and writes down what it heard. Normal code does the rest: it picks the
next question, checks opening hours, tables, dishes and delivery areas, adds up the bill, and saves
nothing before the guest has agreed. PostgreSQL refuses two bookings that overlap. [Why it is built this way](docs/decisions.md).

## Run it on your computer

No Docker is needed. Install [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org) 20.9
or newer, and get:

| What | Where | Free plan |
| --- | --- | --- |
| LiveKit, which carries the calls | A project at [cloud.livekit.io](https://cloud.livekit.io) | Yes |
| Gemini, the main language model | A key from [Google AI Studio](https://aistudio.google.com/apikey) | Yes |
| OpenRouter, the next language model, if you like | A key from [openrouter.ai](https://openrouter.ai/keys) | Yes |
| Groq, the last language model | A key from [console.groq.com](https://console.groq.com/keys) | Yes |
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
| `OPENROUTER_API_KEY` | The OpenRouter key. Empty: it is left out. |
| `LLM_FALLBACK_API_KEY` | The Groq key |
| `DATABASE_URL` | The address of your PostgreSQL database |

**3. Start the voice.** Keep this window open. Without it, the agent is silent.

```
uvx --python 3.12 --with torch==2.14.0 --with tokenizers==0.23.2 --with huggingface-hub==1.32.0 pocket-tts@4.0.1 serve --language english_7m_2026-10 --port 8001
```

**4. Check every key and service**

```
uv run tablecall check
```

**5. Start the rest, each in its own terminal**

```
uv run tablecall api
uv run tablecall agent dev        # joins the calls. Restart it after a change.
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
`uv run python scripts/seed_demo.py` adds made-up guests, bookings, orders and messages in every
branch, and prints codes, so that you can call and ask "Where is my order?". It deletes nothing.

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

- [Setting up a new server](docs/aws-server.md): which AWS machine and disk to choose, and every command
- [Deploying it on a server](docs/aws.md): every step on AWS EC2, with ports, HTTPS, updates, backups
  and a list of problems and their causes
- [Connecting a phone number](docs/phone.md): real calls through LiveKit or Twilio

> [!IMPORTANT]
> Anyone can use the call page, and each call uses your LiveKit minutes and your model quota. Look at
> `MAX_BROWSER_CALLS_PER_DAY` before you share the address.

## Settings

The restaurant is made up. Two files describe it, and you change them to make it yours:

| File | What is in it |
| --- | --- |
| [config/restaurant.toml](config/restaurant.toml) | The branches with their address, directions, parking, tables, opening hours and delivery towns. The rules for bookings and orders. `[facts]`, the answers to common questions. |
| [config/menu.toml](config/menu.toml) | The dishes with their sizes, prices, tags, and other names that guests use |

To let the agent answer one more question, add a line to `[facts]`. With a single branch in the file,
the agent never asks which one, and it knows the menu from the first word.

Everything else is in `.env`, and [.env.example](.env.example) explains every line. The ones you are
most likely to change:

| Setting | At first | What it does |
| --- | --- | --- |
| `LLM_MODEL`, `LLM_BASE_URL` | Gemini 3.5 Flash-Lite | The main model. Any OpenAI-compatible service with tool calling works. |
| `OPENROUTER_CHAT_MODEL` | `nvidia/nemotron-3-ultra-550b-a55b:free` | Takes over when Gemini fails, also in the middle of a call. Any model of OpenRouter that can use tools. |
| `OPENROUTER_REASONING_EFFORT` | `none` | `none` answers at once. A model that always thinks first needs `low`. |
| `LLM_FALLBACK_MODEL`, `LLM_FALLBACK_BASE_URL` | gpt-oss-120b on Groq | Takes over when the ones above fail. Empty: no such model. |
| `LLM_SPARE_MODELS`, `LLM_FALLBACK_SPARE_MODELS` | Filled in for Gemini and Groq | More models of the same service. Free limits count for each model apart, so these answer when a limit is used up. |
| `STT_MODEL` | `tinyasr` | What hears the guest: `tinyasr`, `whisper-tiny.en`, `whisper-base.en`, `whisper-small.en`, or `groq/whisper-large-v3-turbo`, which sends the sound of the calls to Groq. |
| `TTS_MODEL` | `pocket-tts` | The voice: `pocket-tts`, or `kokoro` with [its own server](docs/decisions.md). |
| `MAX_BROWSER_CALLS_PER_DAY` | 60 | Calls from the web page. 0 turns the page off. |
| `MAX_CALLS_PER_DAY` | 60 | Calls by phone |
| `MAX_CALLS_AT_ONCE` | 2 | More calls need a larger server |
| `MAX_CALL_MINUTES` | 6 | The agent says goodbye after this time |
| `STAFF_PHONE` | Empty | A number that takes over a phone call. Empty: the agent takes a message. |
| `STORE_TRANSCRIPTS` | false | Keeps what was said. Tell your callers if you turn it on. |

Restart the API and the agent after a change. The agent's questions, with their order and words, are
one list for bookings in [booking_flow.py](src/tablecall/agent/booking_flow.py), and one for orders in
[order_flow.py](src/tablecall/agent/order_flow.py).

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
| `--llm main openrouter fallback` | Tests the language models apart from each other |
| `--repeat 3` | Runs everything three times, for steadier numbers |
| `--pause 20` | Waits before each sentence, for a model with a small limit per minute |

Close heavy programs first. They slow down everything that runs on your computer.

## Work on the code

The command, the Python package and the database are named `tablecall`, an earlier name.

| Folder | What is in it |
| --- | --- |
| `config/` | The restaurant and its menu |
| `src/tablecall/bookings.py`, `orders.py` | The rules for bookings and for orders |
| `src/tablecall/menu.py`, `customers.py` | Prices and finding a dish by its spoken name, and the guests |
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
uv run python -m evals.conversations            # 25 conversations with your real model
uv run python -m evals.speech recordings/       # word errors on your own recordings
cd web && npm run typecheck && npm test         # npm test needs Node.js 22.6 or newer
```

`pytest` uses a database named `tablecall_test`, with user and password `tablecall`. Set
`TEST_DATABASE_URL` for another one. It gets emptied.

It covers the rules for bookings and orders, 20 bookings at the same moment, payments, the API, a
database that fails while saving, and whole conversations where a scripted model makes mistakes on
purpose.

The 25 conversations use a large part of a free day's quota. Use `--only order` or `--branches` for some
of them, and `--pause 25` to stay below the limit per minute.

### Measured so far

All with typed words, in `evals.conversations` on 1 January 2027. Each conversation ran once.

**The agent of today**, which asks for the branch first, passed **8 of 8** conversations with all
branches (`--branches`). The model was Gemini 3.1 Flash-Lite, the first spare one. The other 17 have not
run with this version yet, because the daily limit of the main model was used up.

Nemotron 3 Ultra on OpenRouter took only one of these conversations alone, and passed it. The smaller
Nemotron 3.5 Lightning failed the same one: it named the desserts itself and did not show them. It also
failed `tablecall check`, because it asked back six times out of six where it should have used the tool.

**The version before it** passed **17 of 23** with Gemini 3.5 Flash-Lite, and gpt-oss-120b on Groq as
the second model.

- Two failed because the agent took a message for the staff where it should have asked what was wrong.
  That is changed and tested with a scripted model, but not yet with the real one.
- Four orders stopped because both free daily limits were used up. The same four had passed in a run
  with only the orders, a little earlier.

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

**Names of dishes and towns** are harder. Speech recognition now gets the names from both config files.
On ten sentences with them, again in a synthetic voice, `whisper-base.en` heard 17% of the words wrong
instead of 30%. `tinyasr` changed from 21% to 20%.

**Choose a capable model.** Qwen3 4B, a small model that runs on a laptop, often forgot to use the
tools and passed 4 of 10 conversations in an older version. When it failed, it saved nothing wrong. Run
`evals.conversations` with your own keys before you trust a model with guests.

## Limits

- English only. TinyASR has other languages, but the voice and the instructions are English.
- Names and numbers are the weakest point of the speech recognition.
- The restaurant, its menu and its prices are made up. There is no text message or email after a
  booking or an order.
- There is no online payment. The staff take cash or card and press a button. Receipts print
  through the browser. The POS is not connected to a card machine, and it is not a tax record.
- All staff share one password, so the page does not know who did what.
- A caller's number can be faked, so it is not strong proof of who is calling.
- Free model plans are small. On 1 January 2027, Gemini 3.5 Flash-Lite stopped at 15 requests a
  minute, which is enough for one call at a time. gpt-oss-120b on Groq stopped at 10 requests and
  8,000 tokens a minute, which is about two answers with the whole menu in the instructions, and at 100
  requests a day. Gemini stopped at 500 requests a day. OpenRouter allows 20 requests a minute and 50 a
  day for all its free models together, or 1,000 a day after you have once bought 10 credits
  ([its limits](https://openrouter.ai/docs/api/reference/limits)). The spare models have limits of their own, so
  calls go on for longer, but not without end. Then the agent asks the guest to repeat, and after the
  second failure in a row it says that there is a technical problem. Use a paid plan for real guests.

- Free plans cost privacy. [Google](https://ai.google.dev/gemini-api/terms) may use what it gets on the
  free plan to improve its products, and NVIDIA
  [logs what its free models on OpenRouter get](https://openrouter.ai/models/nvidia/nemotron-nano-9b-v2:free).
  Both ask you not to send personal data, and a call has names and phone numbers in it. Use paid plans
  for real guests.

## Credits

[LiveKit Agents](https://github.com/livekit/agents) (Apache 2.0),
[livekit-plugins-tinyasr](https://github.com/jaffarjawed/livekit-plugins-tinyasr) (MIT), TinyASR
(Apache 2.0), [Whisper](https://github.com/openai/whisper) and
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT), Pocket TTS (code MIT, model CC BY
4.0). The voice is "alba", acted by Alba MacKenna, from
[Kyutai's voices](https://huggingface.co/kyutai/tts-voices) (CC BY 4.0). The recorded guest of the
benchmark was made with Pocket TTS and Kyutai's donated voice "marius".

The code of this project is under the [MIT license](LICENSE).
