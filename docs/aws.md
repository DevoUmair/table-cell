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
| Type | 4 virtual cores and 8 GB of memory, such as `c6a.xlarge` |
| Disk | 30 GB, gp3 |
| Address | Attach an Elastic IP, or the address changes every time you stop the server |

[Setting up a new server](aws-server.md) has every click and command for this, in order.

On 2 January 2027, a `c6a.xlarge` in Mumbai [cost $0.0935 an hour](https://aws.amazon.com/ec2/pricing/on-demand/),
so about $68 for a month without a stop. **Stop the instance when you are not showing the demo.**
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

If you have no domain, a free name from [DuckDNS](https://www.duckdns.org) works too.

## 4. Deploy from GitHub

[ci-cd.yml](../.github/workflows/ci-cd.yml) has three parts. A pull request runs only the first one.

| Part | Runs on | What it does |
| --- | --- | --- |
| Continuous Integration | GitHub | Tests the Python code, the web pages and the Docker files |
| Continuous Delivery | GitHub | Builds the images and stores them in Amazon ECR, named after the commit |
| Continuous Deployment | Your server `table-cell-ec2` | Gets the images, saves the database, starts the new version, checks it, and goes back to the old version if it fails |

You connect the two once, in five steps.

### Amazon ECR and a key for GitHub

Open **CloudShell** in the AWS console, in the region of the server:

```
aws ecr create-repository --repository-name table-cell

# Deletes old images by itself. The five newest stay.
curl -fsSLO https://raw.githubusercontent.com/DevoUmair/table-cell/main/deploy/aws/ecr-lifecycle.json
aws ecr put-lifecycle-policy --repository-name table-cell --lifecycle-policy-text file://ecr-lifecycle.json

# A user that can only store and get images
aws iam create-user --user-name table-cell-github
aws iam attach-user-policy --user-name table-cell-github \
  --policy-arn arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser
aws iam create-access-key --user-name table-cell-github
```

The last command shows the key once. You need it in the next step.

### The secrets

In the GitHub repository, open **Settings > Environments**, and make an environment named `production`.
Under **Deployment branches and tags**, allow only `main`. Then add these **environment secrets**:

| Secret | Value |
| --- | --- |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | The key from CloudShell |
| `AWS_REGION` | The region of the server, such as `ap-south-1` |
| `ECR_REPOSITORY_NAME` | `table-cell` |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | From LiveKit Cloud |
| `LLM_API_KEY` | The Gemini key |
| `STAFF_PASSWORD` | The password of the staff page |
| `SESSION_SECRET` | A random text with 32 characters or more |
| `POSTGRES_PASSWORD` | A random text with only letters, numbers, `-`, `_` and `.` |
| `SITE_ADDRESS` | The domain name, such as `book.example.com`. It turns on HTTPS. |

These are optional: `OPENROUTER_API_KEY`, `LLM_FALLBACK_API_KEY` (the Groq key), `STT_API_KEY` and `STAFF_PHONE`.
`python3 scripts/make_env.py` makes good random texts, if you have no `.env` yet.

Every other line of [.env.example](../.env.example) can be an **environment variable** on the same page,
for example `STT_MODEL` with the value `whisper-base.en`. Variables are visible in the public log.

**Do not change `POSTGRES_PASSWORD` after the first deployment.** The database keeps the first one, so
the next version could not sign in.

### Docker on the server

This does step 3 of [Setting up a new server](aws-server.md). Skip it if you have done that step already.

```
curl -fsSLO https://raw.githubusercontent.com/DevoUmair/table-cell/main/deploy/aws/setup.sh
sudo bash setup.sh
```

### Protect the server

> [!WARNING]
> This repository is public. The next step connects your server to it. Without this step, a stranger's
> pull request could then run its own commands on your server, where your keys are. GitHub therefore
> advises against such a connection for a public repository.

Do one of these:

- make the repository private, which is the safest, or
- open **Settings > Actions > General > Approval for running fork pull request workflows from
  contributors**, and choose the option that asks for **all external contributors**. Then never approve
  a pull request that changes `.github/` or that you have not read.

### The runner on the server

The runner is a small program that waits for work from GitHub, so GitHub needs no SSH key and no open
port. In the repository, open **Settings > Actions > Runners > New self-hosted runner**, and choose
**Linux** and **x64**. On the server, run the commands under **Download**, and then these, with the token
from that page:

```
./config.sh --url https://github.com/DevoUmair/table-cell --unattended --labels table-cell-ec2 --token <token>
sudo ./svc.sh install && sudo ./svc.sh start
```

The page **Runners** then shows it as **Idle**. It starts again by itself after a restart.

### The first deployment

Press **Actions > CI/CD > Run workflow**. The first one takes the longest, because it builds the voice
and the server downloads the speech models. After that, every push to `main` deploys by itself, except
one that changes only `docs/` or `README.md`.

- A missing secret stops the run with its name, before anything changes on the server.
- After a change of a secret or a variable, press **Run workflow** again.
- The last step but one tests your keys and the web address. It warns, and does not go back, because an
  older version would have the same problem.
- The log is public, like the repository. It shows no keys and nothing about calls. When a version does
  not start, its messages are on the server, in `~/tablecell-live/failed.log`.

## 5. Check it

On the server:

```
cd ~/tablecell-live
docker compose ps                         # every service is "running" or "healthy"
docker compose exec api tablecall check   # tests the keys, the database, the voice and both models
```

| Page | For |
| --- | --- |
| `https://book.example.com` | Guests. Press **Start call** and book a table. |
| `https://book.example.com/staff` | Staff. The password is `STAFF_PASSWORD`. |
| `https://book.example.com/benchmark` | You. How fast the agent answers, with the same password. |

To measure this server, while nobody is calling:

```
docker compose exec agent tablecall benchmark --stt tinyasr whisper-base.en
```

Anyone can open the first page, and each call uses your LiveKit minutes and your model quota. Look at
`MAX_BROWSER_CALLS_PER_DAY` before you share the address. 0 turns the page off.

To answer a real phone number, go on with [phone.md](phone.md).

## 6. Looking after it

```
cd ~/tablecell-live
docker compose logs --since 1h agent      # what the agent did
docker compose exec -T db pg_dump -U tablecall tablecall > backup.sql
docker compose restart agent              # starts one part again
docker compose down                       # stops everything and keeps the bookings
docker compose up -d                      # starts it again
```

`docker compose down -v` also deletes the database, with every booking.

Each deployment first saves the database in `~/tablecell-live/backups`. The newest seven files stay.
They are on the same disk, so copy one to another place from time to time. A deployment that goes back
to the old version does not turn the database back.

The deployment writes `.env` from the values on GitHub, so change settings there and not on the server.

## 7. Without GitHub

You can also build and start everything on the server itself. Do not mix the two ways on one server.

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
OPENROUTER_API_KEY=...
LLM_FALLBACK_API_KEY=...
SITE_ADDRESS=book.example.com
SECURE_COOKIES=true
```

- `LLM_API_KEY` is the Gemini key, and `LLM_FALLBACK_API_KEY` is the Groq key. The one for OpenRouter
  can stay empty.
- A domain name in `SITE_ADDRESS` turns on HTTPS. Caddy gets the certificate and renews it by itself.
- `SECURE_COOKIES=true` sends the staff sign-in only over HTTPS.
- `DATABASE_URL` stays empty: the database runs in its own container.

Then start everything:

```
docker compose up -d --build
docker compose ps                   # wait until every service is healthy or running
```

The first start downloads the speech models and takes a few minutes.

For an update: `git pull`, and then `docker compose up -d --build`. After a change in `.env`:
`docker compose up -d`.

## When something does not work

| What happens | Look at |
| --- | --- |
| The page does not open | Ports 80 and 443 in the security group, and `docker compose logs web` |
| The browser warns about the certificate | The A record. It must point at this server before Caddy can get a certificate. |
| "The browser allows the microphone only on https" | `SITE_ADDRESS` must be a domain name, and the address must start with `https://` |
| "The assistant is busy with other calls" | `docker compose logs agent`. The agent is not running, or `MAX_CALLS_AT_ONCE` is reached. |
| The conversation appears, but there is no voice | `docker compose logs tts` |
| "I have a technical problem" | The model keys or their quota: `docker compose exec api tablecall check` |
| `docker: unknown command: docker compose` | Docker Compose is missing: `sudo apt install -y docker-compose-v2`. More such messages are in [the server guide](aws-server.md#when-a-deployment-fails). |
| **Continuous Deployment** waits and does not start | The runner. Is the server on? On the page **Runners** it must be **Idle**, with the label `table-cell-ec2`. |
| The API does not start after a new `POSTGRES_PASSWORD` | Put the first password back, and run the workflow again |
| The staff page asks for the password again and again | `SECURE_COOKIES=true` works only on an `https://` address |
