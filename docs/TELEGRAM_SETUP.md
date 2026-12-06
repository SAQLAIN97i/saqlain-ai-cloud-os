# Telegram webhook setup guide

This guide is for the deployment phase. It does not create a public endpoint or connect the bot by itself.

## Required values

Configure these as protected environment variables in the selected runtime:

- `TELEGRAM_BOT_TOKEN` — token issued by BotFather.
- `TELEGRAM_WEBHOOK_SECRET` — a random secret string of 1–256 characters accepted by Telegram's webhook API.
- `TELEGRAM_ALLOWED_USER_IDS` — comma-separated numeric Telegram user IDs.

Never put real values in this repository, GitHub issues, screenshots or chat messages.

## Available WSGI entrypoint

A dependency-free WSGI adapter is now available at `src.telegram.wsgi:application`.
It exposes `GET /health`, `GET /ready`, and `POST /telegram/webhook`.
The adapter caps request bodies at 1 MiB, validates Telegram's secret-token
header, and delegates authorization/reply logic to the existing webhook
handler.

The hosting platform must provide HTTPS termination, protected environment
variables, and outbound HTTPS access to `api.telegram.org`. Use a production
WSGI server or the platform's native WSGI integration; do not expose the
application over public plaintext HTTP.

## Register the webhook

After deploying a compatible HTTPS endpoint, register it using Telegram's official Bot API `setWebhook` method. Supply:
- the deployed HTTPS endpoint URL ending in `/telegram/webhook`
- the same webhook secret configured as `TELEGRAM_WEBHOOK_SECRET`

Do this from a trusted environment. Do not paste the bot token into source files or public URLs, screenshots, issue reports or chat messages.

## Verify

1. Check `GET /health` and `GET /ready` on the deployed service.
2. Check the webhook status using Telegram's `getWebhookInfo` method from a trusted environment.
3. Send `/start` from an allowlisted account.
4. Confirm the bot replies with the acknowledgement.
5. Test from a non-allowlisted account and confirm no reply is sent.
6. Confirm logs contain no tokens, secret headers or message contents.

## Current limitation

The WSGI adapter and its unit tests are implemented, but no HTTPS endpoint
has been deployed and no webhook has been registered. The bot currently sends
only a static acknowledgement; it is not yet connected to Hermes or any
specialist agent. Hosting compatibility remains a separate deployment gate.
