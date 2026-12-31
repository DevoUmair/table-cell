# Connecting a phone number

Do this after a call from the call page works. The agent must be running.

| | LiveKit number | Twilio number, own SIP server |
| --- | --- | --- |
| Who carries the call | LiveKit Cloud | Your AWS server |
| Number | United States only | Many countries |
| Cost, read on 31 December 2026 | One US number and 50 minutes free | US: $1.15 a month and $0.0045 a minute |
| Passing a call to staff | Not possible | Possible |

Check the prices again before you pay: [LiveKit](https://livekit.com/pricing),
[Twilio](https://www.twilio.com/en-us/sip-trunking/pricing/us).

## A LiveKit number

1. In [LiveKit Cloud](https://cloud.livekit.io), open **Telephony > Phone Numbers** and rent a number.
2. Tell LiveKit which agent answers:
   ```
   uv run python scripts/setup_phone.py
   ```
3. On the Phone Numbers page, open the number's menu, choose **Assign dispatch rule**, and pick
   `tablecall`.
4. Call the number.

## A Twilio number on your own server

You need the server from [aws.md](aws.md), with the extra ports open.

1. In `.env`, choose your own LiveKit key and secret. The secret needs 32 characters or more:
   ```
   LIVEKIT_API_KEY=tablecall
   LIVEKIT_API_SECRET=<a long random text>
   LIVEKIT_URL=ws://localhost:7880
   LIVEKIT_PUBLIC_URL=wss://book.example.com
   ```
2. Start everything, now with LiveKit and SIP:
   ```
   docker compose -f compose.yml -f deploy/compose.sip.yml up -d --build
   ```
   If GitHub deploys to this server, set the values of step 1 there instead. Also add the variable
   `COMPOSE_FILE` with the value `compose.yml:deploy/compose.sip.yml`, and run the workflow.
3. Register the number. Add `--allow` for each of
   [Twilio's signalling addresses](https://www.twilio.com/docs/sip-trunking/ip-addresses), so that
   nobody else can call your server directly:
   ```
   docker compose -f compose.yml -f deploy/compose.sip.yml run --rm \
     -v ./scripts:/app/scripts agent python scripts/setup_phone.py \
     --number +15105550100 --allow <address range>
   ```
4. In Twilio, create an **Elastic SIP Trunk**. Under **Origination**, add
   `sip:<your server's public address>:5060;transport=tcp`. Then add your number to the trunk.
5. Call the number.

To pass calls to staff, set `STAFF_PHONE` in `.env` and turn on **Call Transfer (SIP REFER)** in the
Twilio trunk. Without it, the agent takes a message.

## When a call does not work

| What happens | Look at |
| --- | --- |
| It rings and nobody answers | `docker compose logs agent`. The agent must say that it registered. It also stops taking calls when `MAX_CALLS_AT_ONCE` is reached. |
| The call ends at once | The daily limits in `.env`. The staff page then shows "Over the daily limit". |
| Silence, or sound in one direction | The UDP ports in the security group |
| "I have a technical problem" | The model keys or their quota: `docker compose exec api tablecall check` |
