# Docker deployment (API + Telegram + worker process)

This is a self-hosted deployment template, not a hosted service. GitHub stores the source; you must provide a persistent Linux host, DNS/HTTPS reverse proxy, secrets, model servers and any agent runtimes you enable.

## 1. Prepare the host

- Install Docker Engine and the Docker Compose plugin.
- Clone this repository and create a private `.env` file from `.env.example`. Never commit `.env`.
- Configure a strong `SAQLAIN_API_TOKEN` plus `SAQLAIN_ACTOR_ID` (or use `SAQLAIN_API_CREDENTIALS_JSON` for multi-actor API authentication), Telegram bot token, webhook secret, numeric allowlist and exact `TELEGRAM_ACTOR_MAP_JSON` mapping. Replace every placeholder in the example file; placeholder values are not valid production credentials.
- Keep API, Telegram and worker storage paths on the same named Docker volume. The Telegram handler and workspace API must share the same owner-scoped task, approval, queue, media and MausBot plan stores. Use separate data volumes and actor IDs for separate tenants.
- The named agent-workspace volume is mounted at /workspace. Populate it through a trusted deployment process and configure CLI agents to use that path.
- Configure only local model endpoints reachable from the containers. Do not expose model, MCP, worker or agent ports publicly.

## 2. Build and start the control plane

Copy the example environment, then replace every placeholder before starting:

```sh
cp .env.example .env
chmod 600 .env
# Set DOMAIN, ACME_EMAIL, API token/actor, Telegram credentials and allowlist.
docker compose up -d --build api telegram caddy
```

Caddy terminates HTTPS on ports 80/443 and routes normal workspace requests to the API service. It strips the external `/telegram` prefix and forwards `/telegram/webhook` to the Telegram WSGI `/webhook` route. Configure DNS for DOMAIN and register `https://DOMAIN/telegram/webhook` with Telegram's `setWebhook` method, using the exact `TELEGRAM_WEBHOOK_SECRET` as the secret-token header. Do not publish the API or Telegram containers directly to the public internet.

Check through the HTTPS domain:

- `https://DOMAIN/health` for API health.
- `https://DOMAIN/telegram/health` for Telegram process health.
- `https://DOMAIN/telegram/ready` for Telegram configuration readiness.

The Telegram process is deliberately one Gunicorn worker with threads: background media analysis is process-local and is not durable across a crash. Use a persistent host and monitor its logs. For durable media jobs, move the background media pipeline to the shared SQLite queue before relying on it for production workloads.

## 3. Enable a unified agent worker (separate opt-in)

The base image intentionally does not install Hermes, OpenCode, Aider, OpenClaw or OpenHands. Their adapters are present, but each runtime and its dependencies must be installed and pinned in a reviewed derivative worker image. OpenCode's HTTP server must run in the same worker network namespace (or a reviewed sidecar sharing it); CLI and MCP commands must exist inside the worker image. Do not mount the Docker socket into an agent container. Run code/browser agents in separate unprivileged sandboxes with only the intended workspace mounted.

Configure one or more agent enable flags and required workspace/model/runtime variables in `.env`. The default image contains the adapter code but not the agent binaries. For custom runtimes, build a reviewed derivative image and update the agent-worker image/build configuration in compose.yaml. Then start:

```sh
docker compose --profile agent-worker up -d --build agent-worker
```

The worker uses `src.deployment.mausbot_multi_worker:build_supervisor` and one shared lease-aware queue. Run one worker per actor/tenant with its own data volume and actor ID. Do not use the same data volume for multiple tenants.

The worker profile is opt-in because it fails closed when no agent is enabled and because the default image does not include agent CLIs. The worker and API share the same named data volume, including the SQLite plan store used to claim and complete Telegram-dispatched plans. A configured adapter is not proof that its upstream runtime is installed or safe. Verify each agent live before setting its enabled flag.

## 4. Local models and multimodal services

Model servers (Ollama, vLLM, LM Studio, llama.cpp, Qwen-VL/Omni, ASR, MOSS-TTS, ComfyUI/FLUX) are not bundled. Run them on compatible private compute and configure the relevant local endpoint variables. If the model server runs on the host, configure a private container-to-host route supported by your Docker platform; do not assume `127.0.0.1` inside a container refers to the host.

FFmpeg/FFprobe are included in the base image for bounded media sampling. A full video renderer, MOSS-TTS server and image-generation workflow remain separate deployments.

## 5. Operations and recovery

- Back up the named volume while services are stopped or use a consistent SQLite/JSON backup procedure.
- Monitor container restart counts, logs, disk usage, queue age, failed jobs and expired leases.
- Test restoring the entire data volume before accepting important user data.
- Keep Docker images, Python dependencies, model revisions and agent CLIs pinned and scanned.
- API, Telegram and worker containers run as an unprivileged user, drop Linux capabilities, disallow privilege escalation and use a read-only root filesystem with a temporary /tmp. Persistent application data and the agent workspace volume remain writable by design.
- The worker marks an approved MausBot plan as running before adapter execution. If a process crashes after claim, the plan is not automatically replayed; inspect the task/job/plan state and perform operator recovery deliberately to avoid duplicate side effects.

## Cost and known limitations

Docker, Compose, Caddy and this repository software are free/open-source. An always-on Linux host, DNS domain (if not already owned), persistent storage and GPU inference may cost money; a free tier is not guaranteed to provide persistent uptime or GPU resources.

This template does not provision a VPS, DNS, TLS certificates, Telegram bot, API secrets, model weights, GPU drivers, agent CLIs, isolated per-agent sandboxes, browser runtime or production video renderer. It does not make the application publicly reachable by itself. Complete the production acceptance gates in [MausBot production readiness](MAUSBOT_PRODUCTION_READINESS.md) before enabling real agent execution.
