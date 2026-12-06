# Docker deployment (API + Telegram + worker process)

This is a self-hosted deployment template, not a hosted service. GitHub stores the source; you must provide a persistent Linux host, DNS/HTTPS reverse proxy, secrets, model servers and any agent runtimes you enable.

## 1. Prepare the host

- Install Docker Engine and the Docker Compose plugin.
- Clone this repository and create a private `.env` file from `.env.example`. Never commit `.env`.
- Create `workspaces/` and restrict access to the host operator. Ensure the directories mounted into the containers are writable by UID/GID 10001 (for example, `sudo chown -R 10001:10001 workspaces`).
- Configure a strong `SAQLAIN_API_TOKEN` plus `SAQLAIN_ACTOR_ID` (or use `SAQLAIN_API_CREDENTIALS_JSON` for multi-actor API authentication), Telegram bot token, webhook secret, numeric allowlist and exact `TELEGRAM_ACTOR_MAP_JSON` mapping. Replace every placeholder in the example file; placeholder values are not valid production credentials.
- Keep API and Telegram storage paths on the same named Docker volume. The Telegram handler and workspace API must share the same owner-scoped task, approval, queue, media and MausBot plan stores.
- Configure only local model endpoints reachable from the containers. Do not expose model, MCP, worker or agent ports publicly.

## 2. Build and start the control plane

```sh
docker compose build api
docker compose up -d api telegram
```

The API is bound to host loopback port 8000 and Telegram to loopback port 8001. The optional `public` Compose profile includes Caddy with automatic HTTPS. Set `DOMAIN` and `ACME_EMAIL` in `.env`, point DNS A/AAAA records to the host, and start the stack with `docker compose --profile public up -d api telegram caddy`. Caddy routes the workspace API to the API service and preserves Telegram's `/telegram/webhook` path while proxying it to the Telegram service. It also maps `/telegram/health` and `/telegram/ready` to the Telegram health endpoints. Register and verify the webhook with `docker compose exec telegram python -m src.telegram.register_webhook`; it calls Telegram's setWebhook/getWebhookInfo methods using DOMAIN and TELEGRAM_WEBHOOK_SECRET from .env. The public URL is `https://$DOMAIN/telegram/webhook`. Do not publish the API or Telegram containers directly to the public internet; only Caddy should expose ports 80/443.

Check:

- `https://$DOMAIN/health` for API health (send the configured `Authorization: Bearer <SAQLAIN_API_TOKEN>` header).
- `https://$DOMAIN/telegram/health` and `https://$DOMAIN/telegram/ready` for Telegram process/configuration health.

The Telegram process is deliberately one Gunicorn worker with threads: background media analysis is process-local and is not durable across a crash. Use a persistent host and monitor its logs. For durable media jobs, move the background media pipeline to the shared SQLite queue before relying on it for production workloads.

## 3. Enable a unified agent worker (separate opt-in)

The base image intentionally does not install Hermes, OpenCode, Aider, OpenClaw or OpenHands. Their adapters are present, but each runtime and its dependencies must be installed and pinned in a reviewed derived image or trusted host. Do not mount the Docker socket into an agent container. Run code/browser agents in separate unprivileged sandboxes with only the intended workspace mounted.

Build your reviewed image and set `SAQLAIN_WORKER_IMAGE` to it. Configure one or more agent enable flags and required workspace/model/runtime variables in `.env`. Then start:

```sh
docker compose --profile agent-worker up -d agent-worker
```

The worker uses `src.deployment.mausbot_multi_worker:build_supervisor` and one shared lease-aware queue. Run one worker per actor/tenant; use separate data volumes and actor IDs for separate tenants. Do not use the shared data volume for multiple tenants unless the deployment has been explicitly designed and tested for that isolation model.

The worker profile is opt-in because it fails closed when no agent is enabled and because the default image does not include agent CLIs. A configured adapter is not proof that its upstream runtime is installed or safe. Verify each agent live before setting its enabled flag.

## 4. Local models and multimodal services

Model servers (Ollama, vLLM, LM Studio, llama.cpp, Qwen-VL/Omni, ASR, MOSS-TTS, ComfyUI/FLUX) are not bundled. Run them on compatible private compute and configure the relevant local endpoint variables. If the model server runs on the host, configure a private container-to-host route supported by your Docker platform; do not assume `127.0.0.1` inside a container refers to the host.

FFmpeg/FFprobe are included in the base image for bounded media sampling. A full video renderer, MOSS-TTS server and image-generation workflow remain separate deployments.

## 5. Operations and recovery

- Back up the named volume while services are stopped or use a consistent SQLite/JSON backup procedure.
- Monitor container restart counts, logs, disk usage, queue age, failed jobs and expired leases.
- Test restoring the entire data volume before accepting important user data.
- Keep Docker images, Python dependencies, model revisions and agent CLIs pinned and scanned.
- The container runs as an unprivileged user, drops Linux capabilities, disallows privilege escalation and uses a read-only root filesystem. Persistent application data and workspace mounts remain writable by design.
- The worker marks an approved MausBot plan as running before adapter execution. If a process crashes after claim, the plan is not automatically replayed; inspect the task/job/plan state and perform operator recovery deliberately to avoid duplicate side effects.

## Known limitations

This template does not provision a VPS, DNS/domain, Telegram bot or API secrets, model weights, GPU drivers, agent CLIs, isolated per-agent sandboxes, browser runtime or production video renderer. Caddy can obtain TLS certificates automatically after DNS and DOMAIN/ACME_EMAIL are configured. It does not make the application publicly reachable by itself. Complete the production acceptance gates in [MausBot production readiness](MAUSBOT_PRODUCTION_READINESS.md) before enabling real agent execution.
