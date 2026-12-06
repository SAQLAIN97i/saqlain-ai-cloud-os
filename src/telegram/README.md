# Telegram adapter

The Telegram integration currently has two tested layers:

- Framework-neutral update authorization and reply logic.
- Secret-header-validated webhook processing.
- A dependency-free WSGI adapter at `src.telegram.wsgi:application` for
  hosting platforms that accept WSGI applications.

## WSGI deployment

Use a production WSGI server (or a platform-native WSGI adapter) and configure:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_ALLOWED_USER_IDS`

The app exposes `GET /health`, `GET /ready`, and
`POST /telegram/webhook`. The webhook body is capped at 1 MiB and Telegram's
secret-token header is checked before any reply is sent. Terminate HTTPS at
the hosting platform or a trusted reverse proxy; never expose this WSGI app
over public plaintext HTTP.

Example WSGI target: `src.telegram.wsgi:application`.

## Current bot behavior

The allowlisted bot currently returns a static connection acknowledgement. It
does not yet invoke Hermes, models, agents, tools, file access or video
rendering. Those features remain blocked until a trusted runtime, adapters,
and approval boundaries are deployed and verified.

See `docs/TELEGRAM_SETUP.md` for webhook registration and verification.
Never commit real tokens or secret values.
