# Telegram webhook setup guide

This guide is for the deployment phase. It does not create a public endpoint or connect the bot by itself.

## Required values

Configure these as protected environment variables in the selected runtime:

- `TELEGRAM_BOT_TOKEN` — token issued by BotFather.
- `TELEGRAM_WEBHOOK_SECRET` — a random secret string of 1–256 characters accepted by Telegram's webhook API.
- `TELEGRAM_ALLOWED_USER_IDS` — comma-separated numeric Telegram user IDs.

Never put real values in this repository, GitHub issues, screenshots or chat messages.

## Required runtime contract

The hosting platform must provide an HTTPS request handler that can:
1. Read the request body as raw bytes.
2. Read the `X-Telegram-Bot-Api-Secret-Token` header.
3. Call `process_webhook(...)` from `src.telegram.webhook`.
4. Return the resulting HTTP status and JSON response.
5. Make outbound HTTPS requests to `api.telegram.org`.

The platform-specific HTTP entrypoint is intentionally not implemented until the hosting platform and its request/response contract are selected.

## Register the webhook

After deploying a compatible HTTPS endpoint, register it using Telegram's official Bot API `setWebhook` method. Supply:
- the deployed HTTPS endpoint URL
- the same webhook secret configured as `TELEGRAM_WEBHOOK_SECRET`

Do this from a trusted environment. Do not paste the bot token into source files or public URLs, screenshots, issue reports or chat messages.

## Verify

1. Check the webhook status using Telegram's `getWebhookInfo` method from a trusted environment.
2. Send `/start` from an allowlisted account.
3. Confirm the bot replies with the acknowledgement.
4. Test from a non-allowlisted account and confirm no reply is sent.
5. Confirm logs contain no tokens, secret headers or message contents.

## Current limitation

No HTTPS endpoint has been deployed and no webhook has been registered. The handler is a tested application component only. Hosting compatibility remains a separate deployment gate.
