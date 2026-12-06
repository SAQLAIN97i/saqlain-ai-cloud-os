# Run MausBot in a free cloud workspace (no personal server)

This is the supported **development / on-demand** deployment path for an owner who does not have a VPS or personal server. It runs the MausBot API, a local Qwen3-4B model server and an OpenCode-, Hermes- and OpenClaw-enabled worker together inside one GitHub Codespace. Telegram starts when its owner token and numeric allowlist are configured. Your Android phone is only the browser/remote-control device; the code and worker processes execute in the cloud workspace.

## What this does and does not provide

- No VPS purchase, SSH server administration or local PC is required.
- The Codespace is a remote Linux VM, not a permanent server.
- On a personal GitHub Free account, GitHub currently includes 120 Codespaces core-hours and 15 GB-month storage per month. On a 2-core machine, 120 core-hours is up to 60 active hours. Usage is limited and resets monthly.
- Codespaces stop after an idle timeout (30 minutes by default) and have a maximum lifetime of 12 hours. A stopped Codespace cannot receive Telegram webhooks or execute background jobs.
- To avoid surprise charges, either do not add a payment method or, if you add one, set the Codespaces spending limit to $0. Once included quota is exhausted, additional usage is blocked under that limit.
- This is suitable for development, testing and on-demand sessions, **not a 24/7 always-on bot**.
- A free Codespace does not include a GPU. This profile uses Qwen3-4B GGUF Q4_K_M (about 2.5 GB) on CPU with a 4K context and two threads. It is a practical no-model-API-key starting point, but generation will be slower than a GPU. High-quality vision, audio, image/video generation and heavy rendering are not included in this CPU profile.
- The Codespaces worker image installs OpenCode CLI v2.4.5, Hermes CLI and OpenClaw Gateway and routes all three to the local Qwen3-4B server without a hosted model API key. The default agent workspace and its memory files are stored under `workspaces/`, which is Git-ignored by default. The OpenCode server and OpenClaw Gateway bind only to loopback inside the worker container; their generated password/token credentials are passed only to that worker. Other agent CLIs (Aider and OpenHands) are not bundled; keep them disabled until their runtimes and isolated services are installed.

Check your own remaining allowance in GitHub billing before creating a Codespace. GitHub's current quota and idle-timeout rules are documented in [Codespaces included usage](https://docs.github.com/en/codespaces/troubleshooting/troubleshooting-included-usage) and [Codespaces billing](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces).

## Create the cloud workspace from Android

1. [Open MausBot directly in GitHub Codespaces](https://codespaces.new/SAQLAIN97i/saqlain-ai-cloud-os) while signed in to your personal account. If the link opens the repository instead, choose **Code → Codespaces → Create codespace on main**.
2. Open **Code → Codespaces → Create codespace on main**.
3. Select the smallest available machine (2 cores) to conserve included core-hours.
4. Wait for the dev container to finish setup. It generates private API, OpenCode and OpenClaw credentials in the ignored .env file, then downloads and starts a CPU-only Qwen3-4B local model, builds the OpenCode/Hermes/OpenClaw worker image, and waits for the agent worker health check before reporting readiness. The first model download is about 2.5 GB and can take several minutes.
5. Open the **Ports** tab. Port 8000 is the authenticated MausBot API/web workspace; keep it private. Port 8001 is the Telegram webhook and must be public for Telegram to reach it. The webhook validates Telegram’s secret header and the configured numeric owner allowlist.
6. To use Telegram, create a bot with BotFather and obtain your numeric Telegram user ID. Add these as Codespaces repository or account secrets named TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_IDS before creating the Codespace. Never put tokens in Git commits, issue comments or chat messages.

The generated API token is stored in .env inside the Codespace. Do not print it in logs or expose it to browser JavaScript. Use the existing authenticated API client/session flow.

Before deleting a Codespace, export or commit important files from `workspaces/`. That folder is Git-ignored, and its contents plus Docker volumes are removed when the Codespace is deleted.

## Telegram webhook

1. The devcontainer marks port 8001 public automatically; keep port 8000 private.
2. On startup, MausBot derives the HTTPS forwarded hostname from Codespaces and runs `python -m src.telegram.register_webhook` for you.
3. Confirm the bot receives a private message and that only the configured numeric user ID is accepted.
4. If the Codespace hostname changes, restart the devcontainer so it refreshes `DOMAIN` and re-registers the webhook. To re-register manually after updating `DOMAIN` in `.env`, run `docker compose exec -T telegram python -m src.telegram.register_webhook`.

The forwarded hostname may change when a Codespace is recreated. Re-register the webhook whenever the public port URL changes. The webhook is unavailable while the Codespace is stopped.

## Enable agents safely

The Codespaces worker image installs OpenCode v2, Hermes CLI and OpenClaw Gateway and routes all three to the local Qwen3-4B server without a hosted model API key. The OpenCode server and OpenClaw Gateway bind only to loopback inside the worker container; their generated passwords/tokens are passed only to that worker. Other agent CLIs (Aider and OpenHands) are not bundled; keep them disabled until their runtimes and isolated services are installed. Before enabling another adapter:

1. Install its exact upstream CLI or start its service in the Codespace environment.
2. Check the official installation and license terms, pin a release/version, and run its own health check.
3. Configure only that agent's required MAUSBOT_* variables in the ignored .env.
4. Enable one specialist at a time, then run an owner-bound approval and harmless end-to-end task.
5. Keep agent credentials separate from Telegram/API credentials. Do not put secrets in task prompts.

Hermes is installed in the Codespaces worker image using the [official non-interactive installer](https://hermes-agent.nousresearch.com/docs/getting-started/installation), with computer-use omitted in the headless workspace. OpenClaw is installed at a pinned release and its [Gateway](https://docs.openclaw.ai/gateway) exposes only its loopback OpenAI-compatible endpoint to the MausBot worker. OpenCode v2 is installed at a pinned release and its password-protected API server is also loopback-only. The local model is [Qwen3-4B-GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF), Apache-2.0, served by [llama.cpp](https://github.com/ggml-org/llama.cpp). Aider and OpenHands still require separate upstream runtime images and configuration.

For production-grade per-agent isolation, use dedicated containers and mounts rather than treating a shared worker process as a kernel security boundary. See [worker security boundary](WORKER_SECURITY_BOUNDARY.md).

## Start, stop and resume

From the Codespace terminal:

```bash
docker compose --profile local-model --profile agent-worker ps
docker compose --profile local-model --profile agent-worker logs --tail=100
docker compose --profile local-model --profile agent-worker down
bash .devcontainer/start.sh
```

Stopping the Codespace pauses all services. Persistent files inside the Codespace storage survive a normal stop/start, but deleting/rebuilding the Codespace deletes its local data unless you export/back it up first. Do not store the only copy of important creative work or private media there.

## Completion gate

The cloud workspace is considered operational only after all of the following pass in the live Codespace:

- [ ] API health check passes with authentication.
- [ ] Unified worker starts and reports a heartbeat.
- [ ] OpenCode, Hermes and OpenClaw each complete an approved task against the local Qwen3 model and return durable results.
- [ ] A task is planned by MausBot, requires approval, is executed by the worker and returns a durable result.
- [ ] Telegram webhook is registered and owner allowlisting is verified (if Telegram is enabled).
- [ ] Stop/restart preserves task state and the webhook is re-registered if its URL changed.

This path is intentionally honest about the difference between a reproducible cloud development workspace and a continuously available production server.
