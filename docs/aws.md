# Deploying it on a server

This runs everything with Docker on one Ubuntu server. The example is AWS EC2, but any Ubuntu 24.04
server with a public address works in the same way.

Hosts for static pages, such as GitHub Pages, are not enough: the agent and the voice are programs
that must run all the time.

## Before you start

You need:

- a [LiveKit Cloud](https://cloud.livekit.io) project: its URL, API key and API secret
- a [Gemini API key](https://aistudio.google.com/apikey), and a [Groq key](https://console.groq.com/keys)
  for the second model
- a domain name that you can point at the server. Without HTTPS, browsers do not allow the microphone.

## 1. The server

| Setting | Value |
| --- | --- |
| System | Ubuntu Server 24.04, x86-64 |
| Type | 4 virtual cores and 8 GB of memory, such as `c7i.xlarge` |
| Disk | 30 GB, gp3 |
| Address | Attach an Elastic IP, or the address changes every time you stop the server |

A `c7i.xlarge` in Mumbai costs [about $0.18 an hour](https://www.doit.com/compute/spot/ap-south-1/c7i.xlarge),
so about $130 for a month without a stop. **Stop the instance when you are not showing the demo.**
A stopped server still costs a little for the disk and the Elastic IP. Set a budget alert in AWS.

Smaller servers may work for one call at a time. Measure before you choose one.

## 2. The ports

| Port | Open to | Why |
| --- | --- | --- |
| 22 TCP | Your own address only | SSH |
| 80 and 443 TCP | Everyone | The call page, the staff page and the certificate |
| 7881 TCP, 50000-50200 UDP | Everyone | Only with your own SIP server: calls from a browser |
| 5060 TCP and UDP | Your SIP provider's addresses | Only with your own SIP server |
| 10000-10200 UDP | Your SIP provider's addresses | Only with your own SIP server: the sound |

With LiveKit Cloud, the agent only makes outgoing connections, so it needs no open port.

## 3. The domain name

Add an **A record** for a name such as `book.example.com` that points at the server's public address.
Do this before the first start, because the certificate is requested then.

## 4. The software

```
git clone https://github.com/DevoUmair/table-cell.git tablecell && cd tablecell
sudo bash deploy/aws/setup.sh       # installs Docker and turns on security updates
exit                                # and sign in again, so that you may use Docker
cd tablecell
python3 scripts/make_env.py         # writes .env with random passwords
nano .env
```

Fill in these lines of `.env`:

```
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...
LLM_API_KEY=...
LLM_FALLBACK_API_KEY=...
SITE_ADDRESS=book.example.com
SECURE_COOKIES=true
```

- `LLM_API_KEY` is the Gemini key, and `LLM_FALLBACK_API_KEY` is the Groq key.
- A domain name in `SITE_ADDRESS` turns on HTTPS. Caddy gets the certificate and renews it by itself.
- `SECURE_COOKIES=true` sends the staff sign-in only over HTTPS.
- `DATABASE_URL` stays empty: the database runs in its own container.

Then start everything:

```
docker compose up -d --build
docker compose logs -f agent        # wait until it says that the worker is registered
```

The first start downloads the speech models and takes a few minutes.

## 5. Check it

```
docker compose ps                         # every service is "running" or "healthy"
docker compose exec api tablecall check   # tests the keys, the database, the voice and both models
```

| Page | For |
| --- | --- |
| `https://book.example.com` | Guests. Press **Start call** and book a table. |
| `https://book.example.com/staff` | Staff. The password is `STAFF_PASSWORD` in `.env`. |

Anyone can open the first page, and each call uses your LiveKit minutes and your model quota. Look at
`MAX_BROWSER_CALLS_PER_DAY` in `.env` before you share the address. 0 turns the page off.

To answer a real phone number, go on with [phone.md](phone.md).

## 6. Looking after it

```
docker compose logs --since 1h agent      # what the agent did
docker compose exec -T db pg_dump -U tablecall tablecall > backup.sql
git pull && docker compose up -d --build  # an update; calls in progress may finish first
docker compose up -d                      # after a change in .env
docker compose down                       # stops everything and keeps the bookings
```

`docker compose down -v` also deletes the database, with every booking.

## When something does not work

| What happens | Look at |
| --- | --- |
| The page does not open | Ports 80 and 443 in the security group, and `docker compose logs web` |
| The browser warns about the certificate | The A record. It must point at this server before Caddy can get a certificate. |
| "The browser allows the microphone only on https" | `SITE_ADDRESS` must be a domain name, and the address must start with `https://` |
| "The assistant is busy with other calls" | `docker compose logs agent`. The agent is not running, or `MAX_CALLS_AT_ONCE` is reached. |
| The conversation appears, but there is no voice | `docker compose logs tts` |
| "I have a technical problem" | The model keys or their quota: `docker compose exec api tablecall check` |
| The staff page asks for the password again and again | `SECURE_COOKIES=true` works only on an `https://` address |
