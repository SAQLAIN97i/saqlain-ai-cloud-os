# MausBot production readiness and deployment gates

This runbook turns the repository's current implementation into a safe, verifiable deployment. It deliberately separates code that exists from services that must be installed and operated by the owner.

## 1. System boundary

MausBot is the single user-facing control plane. It owns authentication, request intake, intent/capability planning, agent selection, approval decisions, dispatch, progress aggregation and final responses.

Hermes is a specialist execution runtime behind MausBot. OpenCode, Aider, OpenClaw, OpenHands, browser automation, research, vision, ASR, TTS, image generation and video rendering are adapters or services selected by capability. No specialist may bypass MausBot's owner scope, policy checks or approval gates.

The Android/Telegram/web clients are interfaces, not compute hosts. The persistent API, queue workers, databases, model servers and media storage must run on a machine or hosted service that remains online. GitHub stores source code; it is not the runtime.

## 2. Current implementation versus live services

| Component | Repository state | Required live validation |
|---|---|---|
| MausBot registry, capability router, dry-run planning and approval-aware dispatch | Implemented | Multi-user and restart/recovery tests on target host |
| Local OpenAI-compatible text-model adapter | Implemented | Connect Ollama, vLLM, LM Studio or llama.cpp on loopback |
| OpenCode, Hermes, Aider and OpenClaw adapters | Approval-gated adapters implemented | Install each runtime separately; test least-privilege workspace and local model |
| OpenHands, browser and research specialists | Catalog/architecture only or deployment-provided | Implement and contract-test a trusted adapter before enabling |
| Telegram text and media routing | Implemented behind configuration | Configure bot/webhook, allowlist, HTTPS ingress and persistent process |
| Vision, Omni, ASR and TTS adapters | Implemented as opt-in adapters | Install compatible model server and weights; run capability-specific tests |
| ComfyUI + FLUX image generation | Adapter and workflow contract implemented | Install ComfyUI, pin workflow/nodes, verify model license and GPU memory |
| Video storyboard/render orchestration | Queue and storage contracts implemented | Install FFmpeg/FFprobe and a real renderer; test long jobs and crash recovery |
| Durable multi-step plan/child-job orchestration | Persisted plans, bounded dependency-aware workflows, child-plan claims and aggregate results are implemented; queue job results are now persisted | Validate crash recovery, partial workflow resume policy and end-to-end result delivery on the target host |
| Production operations | Not complete | HTTPS proxy, process supervisor, backups, quotas, metrics and restore drill |

A catalog entry or adapter class does not mean an agent is installed, healthy or operational.

## 3. Deployment topology

Use separate trust boundaries:

1. **Ingress/API:** HTTPS reverse proxy, Telegram webhook and authenticated workspace API. Do not expose worker or model ports.
2. **Control-plane process:** MausBot HTTP API, task/approval stores, registry, audit events and SQLite queue. Use a persistent volume with restrictive permissions.
3. **Worker processes:** one isolated worker per actor/tenant for the current tenant-scoped runtime. Each worker receives only its own data directory, approved project mounts and required secrets.
4. **Inference services:** loopback/private-network-only model servers. Keep model credentials out of browser code and Telegram payloads.
5. **Media storage:** private owner-scoped storage with quotas and backup/retention policies. Never expose raw filesystem paths or public asset URLs.

Do not put the API, all agents, model servers and arbitrary code execution into one unrestricted process or container.

## 4. Minimum safe bring-up sequence

### Gate A — host and persistence

- Choose a persistent Linux host with enough RAM, storage and CPU for the API, queue and selected workers.
- Add a dedicated unprivileged service account.
- Create a private absolute `SAQLAIN_DATA_DIR`; ensure only the service account can read it.
- Configure a long random API token or actor-mapped credentials. Never reuse a Telegram bot token as an API token.
- Put the WSGI API behind an authenticated HTTPS reverse proxy. Do not expose the development server directly.
- Run the unit suite and dashboard syntax check before deployment.
- Verify restart persistence by creating a task, approval, registry entry and media record, restarting services, and reading them back.

### Gate B — local text model

- Start one OpenAI-compatible local inference server bound to loopback.
- Register a model with its exact model ID, endpoint, capabilities, context window and license.
- Verify the health/readiness endpoint independently, then call the authenticated MausBot chat endpoint.
- Confirm that private requests never select remote models and that remote routing remains disabled unless consent is explicitly provided for that request.
- Load-test timeout, response-size and concurrency limits before adding more models.

### Gate C — one coding agent

- Start with one specialist (OpenCode is the first supported coding adapter).
- Run it in an unprivileged isolated container with only the intended repository/workspace mounted.
- Use a local model provider allowlist. Keep its endpoint loopback-only and credentials in the worker environment.
- Create an exact task-bound approval, approve it, enqueue once, and verify that the approval cannot be replayed or used by another owner/task.
- Confirm that a worker restart recovers expired leases without duplicate destructive execution.
- Repeat separately for Hermes, Aider and OpenClaw. Do not enable all agents at once.

### Gate D — Telegram

- Create a bot and store the token as a runtime secret.
- Set the numeric user allowlist and map Telegram identities to server-defined actor IDs.
- Enable the MausBot handler only after API authentication and private-chat restrictions are verified.
- Register and verify the webhook over HTTPS with `docker compose exec telegram python -m src.telegram.register_webhook`; it uses the configured bot token, domain and random webhook secret.
- Test text, photo, audio and video using non-sensitive samples; verify size limits, owner isolation and local-only inference.
- Verify that the webhook acknowledges promptly and long-running jobs return a later result.

### Gate E — multimodal and media workers

Enable one capability at a time:
- Vision: verify image MIME/signature checks, request limits and model response schema.
- ASR: verify Hindi and multilingual transcription quality on a representative local test set.
- TTS/voice: verify consent and rights to reference audio, voice-profile ownership, output format and deletion behavior.
- Image generation: use a reviewed ComfyUI API workflow and fixed node IDs; keep generation disabled until the workflow is pinned and validated.
- Video: install FFmpeg/FFprobe and a real renderer, enforce duration/output limits, verify private output storage and test lease loss/restart.
- Omni/video understanding: verify the model actually supports the selected video/audio payload format and bounded sampling; do not describe sampled clips as full continuous analysis.

## 5. Model and agent selection policy

Use the best open-weight model that is compatible with the actual host, license, serving stack and target capability. Do not select a model based on parameter count or benchmark headlines alone.

Maintain a deployment manifest with:
- exact repository/model identifier and immutable revision;
- license and commercial-use constraints;
- serving runtime and pinned version;
- quantization and context settings;
- measured peak RAM/VRAM, latency and throughput;
- evaluation dataset/results for the target language and task;
- enabled capabilities and fallback behavior.

Recommended capability families already represented by the project include Qwen for general/coding/vision, Qwen3-Omni for multimodal perception, Qwen3-ASR for speech recognition, MOSS-TTS for speech synthesis/voice workflows, FLUX through ComfyUI for images, and Wan/HunyuanVideo as future video-generation candidates. These are candidates, not claims that their weights or servers are installed. Verify current upstream license and serving compatibility before pinning.

Keep a small local model for fast routing/classification and a stronger local model for complex reasoning/coding when hardware allows. A model is eligible only after a live health check and capability test. Never silently fall back to a remote provider for private data.

## 6. Security and operations checklist

- [ ] HTTPS ingress, configured bot credentials and successful setWebhook/getWebhookInfo registration.
- [ ] Strong actor-scoped API credentials; no caller-controlled owner IDs.
- [ ] Separate worker process and data root per tenant.
- [ ] Isolated unprivileged containers for code/browser agents.
- [ ] No public model, MCP, worker or OpenClaw Gateway ports.
- [ ] One-time exact task-bound approval for write, external and privileged actions.
- [ ] No shell interpolation; fixed executable, working directory and environment allowlist.
- [ ] Request, upload, output, duration, concurrency and storage quotas.
- [ ] Structured audit events with tokens, prompts and private payloads redacted.
- [ ] Health checks, metrics, alerting and bounded retries.
- [ ] Encrypted off-host backups and a tested restore procedure.
- [ ] Dependency and model revision pinning with license inventory.
- [ ] Recovery test for process crash, expired lease and partial media render.
- [ ] Tenant-isolation test proving a worker bound to actor A cannot claim actor B's jobs, even when agent IDs and task IDs collide.
- [ ] Completed queue results survive process restart and are retrievable only by the owning actor.

## 7. Acceptance criteria

MausBot is ready for personal production use only when all of the following are demonstrated on the target host:

1. A Telegram or web request authenticates to the correct actor.
2. MausBot creates a persisted plan and chooses a healthy compatible agent/model.
3. Local-first policy is enforced; private data cannot route remotely.
4. A privileged task pauses for approval and rejects replay, wrong-owner and wrong-task approvals.
5. The worker executes in its isolated workspace and reports provenance and artifacts.
6. A process restart does not lose accepted work or corrupt task/approval state.
7. Long-running media jobs respect limits and recover safely after worker interruption.
8. The user receives one aggregated result from MausBot, including partial/failure status where appropriate.
9. Logs, metrics, backups and restore have been tested.

Until these tests pass, describe the deployment as development/staging and list the unavailable services explicitly.
