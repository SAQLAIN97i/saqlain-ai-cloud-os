# Docker Compose deployment

This repository includes a repeatable container stack for the authenticated workspace API, Telegram webhook and shared MausBot worker. It is a deployment template, not a hosted service: you still need a Linux host, a DNS name and the optional agent/model runtimes you choose to enable.

## Requirements

- Docker Engine with the Docker Compose plugin.
- A Linux host that remains online, with persistent disk space.
- A DNS name whose A/AAAA records point to the host (Caddy obtains HTTPS certificates automatically).
- A Telegram bot token and webhook secret if Telegram is enabled.
- At least one reviewed agent runtime installed/configured in the worker container before starting the worker profile.

## Configure

1. Copy `.env.example` to `.env` and keep `.env` private (mode 600).
2. Set `DOMAIN` and `ACME_EMAIL` for Caddy.
3. Set a strong random `SAQLAIN_API_TOKEN` and `SAQLAIN_ACTOR_ID` (or actor-mapped API credentials JSON).
4. Set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_ALLOWED_USER_IDS`, `TELEGRAM_MAUSBOT_ENABLED=1`, and `TELEGRAM_ACTOR_MAP_JSON`. For a single allowed user, `SAQLAIN_ACTOR_ID` can be used as the default owner mapping.
5. Keep `SAQLAIN_DATA_DIR` at the shared container path `/var/lib/saqlain-ai-cloud-os`. If you override any store path, use the same value in every service.
6. Enable only agent adapters you have installed and reviewed. The worker factory supports OpenCode, Hermes, Aider, OpenClaw, OpenHands and custom MCP stdio agents. Configure their required workspace, executable, model endpoint and secrets before starting the worker.
7. Point local model provider endpoints at private/loopback services. This image does not download model weights or expose model ports publicly.

## Start the API and Telegram webhook

```sh
cp .env.example .env
chmod 600 .env
# Edit .env before starting; do not leave placeholder secrets.
docker compose up -d --build workspace-api telegram-webhook caddy
```

The workspace API is routed through your domain. Telegram updates are routed to `/telegram/webhook`; the WSGI app validates the Telegram secret-token header and sender allowlist. Register the HTTPS URL with Telegram's `setWebhook` method and provide the same webhook secret as `secret_token`.

Health checks:

- `https://$DOMAIN/health` — workspace API health.
- `https://$DOMAIN/telegram/health` — Telegram WSGI health.
- `https://$DOMAIN/telegram/ready` — Telegram configuration readiness.

## Start the unified agent worker

The worker is intentionally behind the `worker` profile so the base stack can start without agent binaries. After configuring at least one enabled agent and installing its trusted runtime in the worker image, start it:

```sh
docker compose --profile worker up -d --build mausbot-worker
docker compose logs -f mausbot-worker
```

The worker and API share the SQLite queue, task/approval stores, MausBot registry and plan database. The Telegram handler writes the same plan ID into approval metadata and the approved queue payload; the worker claims it atomically and records completion/failure. A worker crash after claim requires operator recovery rather than automatic replay.

## Workspace and runtime notes

- The named `agent-workspace` volume is mounted at `/workspace`. Configure enabled CLI agents to use that path and populate it with repository/project files you want them to access.
- Agent binaries are not bundled into the base image. Build a reviewed derivative image or install the selected runtime through a trusted deployment process before enabling it. Never execute an installer or command received from Telegram.
- FFmpeg/FFprobe are installed in the image. Video sampling remains disabled unless `SAQLAIN_VIDEO_EXTRACTOR_ENABLED=1` and its bounded limits are configured.
- The stack does not include Ollama, vLLM, ComfyUI, Qwen, MOSS-TTS or other model weights. Run those on compatible private compute and register their loopback/private endpoints.
- Keep model, agent and Telegram credentials in `.env` or a secrets manager, not in Git or browser code. Back up the named data volume and test restores.

## Cost and limits

Docker, Compose, Caddy and the repository software are free/open-source. An always-on host, domain (if not already owned), persistent storage and especially GPU inference may cost money. A free-tier host is not guaranteed to provide persistent uptime, storage or GPU resources. The base image is CPU-oriented and does not make large multimodal models run locally by itself.
