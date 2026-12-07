# Run MausBot in a free cloud workspace (no personal server)

This is the supported **development / on-demand** deployment path for an owner who does not have a VPS or personal server. It runs the MausBot API, a local Qwen3-4B model server and an Aider-, OpenCode-, Hermes- and OpenClaw-enabled worker together inside one GitHub Codespace. Telegram starts when its owner token and numeric allowlist are configured. Your Android phone is only the browser/remote-control device; the code and worker processes execute in the cloud workspace.

## What this does and does not provide

- No VPS purchase, SSH server administration or local PC is required.
- The Codespace is a remote Linux VM, not a permanent server.
- On a personal GitHub Free account, GitHub currently includes 120 Codespaces core-hours and 15 GB-month storage per month. On a 2-core machine, 120 core-hours is up to 60 active hours. Usage is limited and resets monthly.
- Codespaces stop after an idle timeout (30 minutes by default) and have a maximum lifetime of 12 hours. A stopped Codespace cannot receive Telegram webhooks or execute background jobs.
- To avoid surprise charges, either do not add a payment method or, if you add one, set the Codespaces spending limit to $0. Once included quota is exhausted, additional usage is blocked under that limit.
- This is suitable for development, testing and on-demand sessions, **not a 24/7 always-on bot**.
- A free Codespace does not include a GPU. This profile uses Qwen3-4B GGUF Q4_K_M (about 2.5 GB) on CPU with a 4K context and two threads. It is a practical no-model-API-key starting point, but generation will be slower than a GPU. High-quality vision, audio, image/video generation and heavy rendering are not included in this CPU profile.
- The Codespaces worker image installs Aider CLI v0.86.0, OpenCode CLI v2.4.5, Hermes CLI and OpenClaw Gateway and routes all four to the local Qwen3-4B server without a hosted model API key. The default agent workspace and its memory files are stored under `workspaces/`, which is Git-ignored by default. The OpenCode server and OpenClaw Gateway bind only to loopback inside the worker container; their generated password/token credentials are passed only to that worker. OpenHands and generic MCP agent runtimes are not bundled; keep those adapters disabled until their runtimes and isolated services are installed.

Check your own remaining allowance in GitHub billing before creating a Codespace. GitHub's current quota and idle-timeout rules are documented in [Codespaces included usage](https://docs.github.com/en/codespaces/troubleshooting/troubleshooting-included-usage) and [Codespaces billing](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces).

## Create the cloud workspace from Android

1. [Open MausBot directly in GitHub Codespaces](https://codespaces.new/SAQLAIN97i/saqlain-ai-cloud-os) while signed in to your personal account. If the link opens the repository instead, choose **Code → Codespaces → Create codespace on main**.
2. Open **Code → Codespaces → Create codespace on main**.
3. Select the smallest available machine (2 cores) to conserve included core-hours.
4. Wait for the dev container to finish setup. It generates private API, OpenCode and OpenClaw credentials plus a local-only Aider configuration in the ignored .env file, then downloads and starts a CPU-only Qwen3-4B local model, builds the Aider/OpenCode/Hermes/OpenClaw worker image, and waits for the agent worker health check before reporting readiness. The first model download is about 2.5 GB and can take several minutes.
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

The Telegram adapter registers the configured local MausBot chat model for each allowlisted owner, so /chat can use the same local Qwen or LocalAI model as the workspace API. When LocalAI is enabled, its multimodal provider settings and optional API key are passed to Telegram explicitly; the Telegram container does not receive the workspace API bearer token, agent CLI credentials, or Caddy settings.


## Enable agents safely

The Codespaces worker image installs Aider CLI v0.86.0, OpenCode v2, Hermes CLI and OpenClaw Gateway and routes all four to the local Qwen3-4B server without a hosted model API key. The OpenCode server and OpenClaw Gateway bind only to loopback inside the worker container; their generated passwords/tokens are passed only to that worker. OpenHands and generic MCP agent runtimes are not bundled; keep those adapters disabled until their runtimes and isolated services are installed. Before enabling another adapter:

1. For OpenHands or another external agent, install its exact upstream CLI or start its service in the Codespace environment.
2. Check the official installation and license terms, pin a release/version, and run its own health check.
3. Configure only that agent's required MAUSBOT_* variables in the ignored .env.
4. Enable one specialist at a time, then run an owner-bound approval and harmless end-to-end task.
5. Keep agent credentials separate from Telegram/API credentials. Do not put secrets in task prompts.

Hermes is installed in the Codespaces worker image using the [official non-interactive installer](https://hermes-agent.nousresearch.com/docs/getting-started/installation), with computer-use omitted in the headless workspace. OpenClaw is installed at a pinned release and its [Gateway](https://docs.openclaw.ai/gateway) exposes only its loopback OpenAI-compatible endpoint to the MausBot worker. OpenCode v2 is installed at a pinned release and its password-protected API server is also loopback-only. The local model is [Qwen3-4B-GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF), Apache-2.0, served by [llama.cpp](https://github.com/ggml-org/llama.cpp). Aider is installed in a dedicated Python virtual environment in the worker image; OpenHands still requires a separately reviewed runtime and configuration.

For production-grade per-agent isolation, use dedicated containers and mounts rather than treating a shared worker process as a kernel security boundary. See [worker security boundary](WORKER_SECURITY_BOUNDARY.md).

## Optional LocalAI multimodal runtime

The Codespaces default remains the small CPU-only llama.cpp Qwen profile. LocalAI is an additional, opt-in inference service for deployments that want one OpenAI-compatible API for text, vision, speech, and supported image-generation models. It starts with no model installed, so it does not silently download several large models or consume storage until you choose them.

Before starting LocalAI, set a strong `LOCALAI_API_KEY` in the ignored `.env` file. You can generate one in the Codespace terminal with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. LocalAI API keys grant full administrative access; keep the service port private and never commit the key. MausBot's LocalAI chat, vision, ASR, Omni, TTS and image adapters reuse this key automatically unless a provider-specific `SAQLAIN_*_API_KEY` override is set.

1. Start the private LocalAI service:

   `docker compose --profile localai up -d localai`

2. Install a suitable model from LocalAI's gallery. For example, a small text model can be installed with:

   `docker compose exec localai sh -lc 'curl -fsS http://localhost:8080/models/apply -H "Authorization: Bearer $LOCALAI_API_KEY" -H "Content-Type: application/json" -d "{\"id\":\"localai@gemma-4-e2b-it-qat-q4_0\"}"'`

   Check installed models with `docker compose exec localai sh -lc 'curl -fsS http://localhost:8080/v1/models -H "Authorization: Bearer $LOCALAI_API_KEY"'`. The install response includes a job UUID; poll it with `docker compose exec localai sh -lc 'curl -fsS http://localhost:8080/models/jobs/<job-id> -H "Authorization: Bearer $LOCALAI_API_KEY"'` until `processed` is true before selecting the model. Query `GET /v1/models/capabilities` with the same Authorization header, which reports the capabilities and input/output modalities actually declared by each installed model. Choose model IDs from that response; do not assume every model supports vision, audio, or tools. Review each model card's license before installing; LocalAI model registration leaves the license unset unless you explicitly provide a verified `SAQLAIN_LOCAL_MODEL_LICENSE`.

3. To route MausBot chat through LocalAI, set these values in the ignored `.env` file (use a new model ID if a different provider is already registered):

   ```dotenv
   SAQLAIN_LOCAL_MODEL_ENABLED=1
   SAQLAIN_LOCAL_MODEL_PROVIDER=LocalAI
   SAQLAIN_LOCAL_MODEL_ID=localai-chat
   SAQLAIN_LOCAL_MODEL_NAME=gemma-4-e2b-it-qat-q4_0
   SAQLAIN_LOCAL_MODEL_ENDPOINT=http://localai:8080/v1
   ```

4. For image understanding, speech recognition, or an omni model, enable only the capability whose matching model you installed and set its model ID and base URL:

   ```dotenv
   SAQLAIN_VISION_ENABLED=1
   SAQLAIN_VISION_BASE_URL=http://localai:8080/v1
   SAQLAIN_VISION_MODEL_ID=<installed-vision-model-id>
   SAQLAIN_ASR_ENABLED=1
   SAQLAIN_ASR_BASE_URL=http://localai:8080/v1
   SAQLAIN_ASR_MODEL_ID=<installed-transcription-model-id>
   SAQLAIN_OMNI_ENABLED=1
   SAQLAIN_OMNI_BASE_URL=http://localai:8080/v1
   SAQLAIN_OMNI_MODEL_ID=<installed-omni-model-id>
   ```

5. For compatible local speech synthesis, configure the existing MOSS-TTS adapter to use LocalAI's speech endpoint:

   ```dotenv
   SAQLAIN_TTS_ENABLED=1
   SAQLAIN_TTS_BASE_URL=http://localai:8080
   SAQLAIN_TTS_MODEL_ID=<installed-compatible-tts-model-id>
   ```

   This adapter expects a 48 kHz stereo WAV response and the MOSS-style request fields; a generic TTS model may not satisfy that contract.

6. For storyboard image generation, select the LocalAI image API instead of ComfyUI:

   ```dotenv
   SAQLAIN_IMAGE_ENABLED=1
   SAQLAIN_IMAGE_PROVIDER=localai
   SAQLAIN_IMAGE_BASE_URL=http://localai:8080
   SAQLAIN_IMAGE_MODEL_ID=<installed-image-model-id>
   ```

7. Restart the API after changing its model settings:

   `docker compose restart api`

   The API and worker share the private Compose network, but LocalAI has no published host port. Keep it that way: if `LOCALAI_API_KEY` is blank, LocalAI has no API authentication; if configured, its API key grants full administrative access. Only trusted services in this Compose project should be allowed to reach it.

To actually process queued storyboard-image and video-render jobs, start the optional video worker on the same private network and persistent data volume:

`docker compose --profile localai --profile video-worker up -d localai video-worker`

Check it with `docker compose --profile video-worker logs --tail=100 video-worker`. This worker receives only the video, TTS, image and LocalAI settings it needs; it does not inherit Telegram bot or MausBot API credentials.

If you want the Hermes worker to use LocalAI too, set `MAUSBOT_HERMES_PROVIDER=custom`, `MAUSBOT_HERMES_BASE_URL=http://localai:8080/v1`, and `MAUSBOT_HERMES_API_KEY` to the same LocalAI key. This key is passed only to the configured Hermes worker process; it is not added to the worker's general environment.

On the smallest Codespaces machine, avoid loading the default Qwen llama.cpp model and a large LocalAI model at the same time. If switching chat inference to LocalAI, stop the Qwen service first with `docker compose --profile local-model stop llama`; use a larger machine if you intentionally need both models resident. Starting LocalAI alone does not preload weights. The Compose profile also limits LocalAI to one resident backend and one concurrent backend request; switching between modality models may unload and reload weights rather than running them all in parallel.

LocalAI supports several backends, but capability and hardware support are model-specific. CPU-only inference is available for some backends; large vision, audio, and image-generation models can exceed a small Codespace's RAM, storage, and CPU budget. Install one model at a time and remove unused model assets when finished. The existing FFmpeg video renderer remains the video assembly path; this integration does not claim that text-to-video generation is enabled. TTS can use the LocalAI endpoint only when the selected speech model is compatible with the existing MOSS-TTS request and 48 kHz stereo WAV response contract.

Official model installation and capability references: [LocalAI model gallery](https://localai.io/docs/models/), [model capability discovery](https://localai.io/docs/api/api-discovery/), [image generation API](https://localai.io/docs/models/capabilities/vision/image-generation/).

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
- [ ] Aider, OpenCode, Hermes and OpenClaw each complete an approved task against the local Qwen3 model and return durable results.
- [ ] A task is planned by MausBot, requires approval, is executed by the worker and returns a durable result.
- [ ] Telegram webhook is registered and owner allowlisting is verified (if Telegram is enabled).
- [ ] Stop/restart preserves task state and the webhook is re-registered if its URL changed.

This path is intentionally honest about the difference between a reproducible cloud development workspace and a continuously available production server.


## Codespaces startup recovery and diagnostics

The Dev Container lifecycle hook intentionally launches MausBot startup in the background so model downloads and container builds do not block the VS Code editor from opening.

- The workspace uses the maintained Python 3.12 Bookworm devcontainer image as its base, rather than layering the Python feature over a generic base image. A small Dockerfile removes the stale Yarn apt source bundled in that upstream image before Docker-in-Docker installs its packages; CI caught and verified both upstream-image issues.
- `.devcontainer/launch.sh` returns immediately and starts a startup supervisor. A kernel-managed `flock` lock prevents duplicate supervisors without relying on a persistent PID file.
- `.devcontainer/startup-supervisor.sh` waits up to 15 minutes for the Docker-in-Docker daemon, then starts the API, local model, and enabled agent worker through `.devcontainer/start.sh`.
- Startup output is written to `logs/codespaces-start.log` (the `logs/` directory is ignored by Git).
- If the `docker` command itself is missing, the Dev Container feature did not install correctly. Check the Codespaces creation log and rebuild the Dev Container after fixing the feature configuration. The startup supervisor cannot install a missing Docker CLI into an already-created container.
- If Docker exists but the daemon is still starting, the supervisor retries automatically; no manual terminal command is needed.

The CI workflow builds the actual Dev Container image and checks that both Docker CLI and Docker Compose v2 are present. This catches feature installation failures before a repository change is considered ready. A successful CI image build still does not prove that a particular live Codespace has rebuilt successfully.
