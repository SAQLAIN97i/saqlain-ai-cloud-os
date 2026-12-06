# Telegram adapter

This folder is reserved for the Telegram interface.

## First implementation scope
The first proof of concept should do only the following:
1. Receive a Telegram update through the deployment method supported by the chosen runtime.
2. Validate the sender ID against an explicit allowlist.
3. Respond with a static acknowledgement such as: Saqlain AI Cloud OS is connected.
4. Log only non-sensitive metadata.
5. Reject unknown senders.

## Deliberately excluded from the first proof of concept
- shell or terminal execution
- browser automation
- file access
- model/API calls
- agent delegation
- video rendering

These capabilities will be added only after authentication, runtime limits and isolation are verified.

## Configuration
Use TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_IDS as protected environment variables. See the root .env.example for placeholder names only. Never commit real values.
