# MausBot host deployment gates

This checklist is the operator hand-off from the source repository to a real, persistent installation. It does not claim that GitHub Actions, a phone, or a Docker image supplies a running agent host.

## Deployment contract

- MausBot is the only user-facing coordinator. Telegram, web and future voice clients call MausBot; specialists never bypass its owner checks, task policy or approval gate.
- Run the API, persistent SQLite stores and worker supervisor on an always-on Linux host with a private data volume.
- Run one worker process per actor/tenant. Do not share one `SAQLAIN_ACTOR_ID` across unrelated users.
- Bind model servers, MCP stdio bridges, OpenCode and OpenClaw gateways to loopback or a private network. Only the authenticated HTTPS ingress is public.
- Start with one local text model and one coding agent. Enable other agents and media capabilities only after their individual live tests pass.
- Keep secrets in the host secret manager or protected environment files. Never commit tokens, passwords, voice reference audio or private media.

## Gate 0 — source and CI

From a clean checkout of `main`:

```bash
git status --short
python -m pip install -r requirements-mcp.txt
node --check web/app.js
python -m unittest discover -s tests -v
cp .env.example .env
docker compose config --quiet
docker build -t saqlain-ai-cloud-os:local .
```

Do not deploy if any command fails. Record the commit SHA and test output in the deployment record.

## Gate 1 — persistent host and identity

1. Create a dedicated unprivileged Linux service account.
2. Create a persistent data directory owned by that account with mode `0700`; use an absolute `SAQLAIN_DATA_DIR`.
3. Configure a high-entropy `SAQLAIN_API_TOKEN` and a stable, server-defined `SAQLAIN_ACTOR_ID`. Do not use the Telegram bot token as the API token.
4. Keep the same data directory and store-path environment across API, Telegram and worker processes.
5. Put Caddy or another maintained reverse proxy in front of the API; enforce HTTPS and request-size/time limits.
6. Keep worker, database, model, MCP and agent ports private.
7. Configure backups outside the host and perform a restore test before accepting valuable work.

Acceptance: create a task, approval, agent registration, memory record and media metadata; restart all services; verify that the same actor can read each record and another actor cannot.

## Gate 2 — local model

Register one OpenAI-compatible model (Ollama, vLLM, LM Studio or llama.cpp) with:
- exact model identifier and immutable model revision;
- loopback endpoint and compatible API path;
- supported capabilities, context limit and license;
- measured peak RAM/VRAM, latency and throughput;
- health-check result and a small capability-specific evaluation.

Verify the authenticated MausBot chat endpoint selects this model. Confirm private requests cannot select a remote provider. A model catalog entry is not a live model.

## Gate 3 — first specialist

Recommended first execution path: OpenCode with a local model, in an unprivileged container and a dedicated project mount.

Configure only the relevant worker variables:
- `SAQLAIN_ACTOR_ID`
- `SAQLAIN_DATA_DIR`
- `MAUSBOT_OPENCODE_ENABLED=1`
- `MAUSBOT_OPENCODE_BASE_URL=http://127.0.0.1:4096`
- `MAUSBOT_OPENCODE_WORKSPACE_DIR` (absolute, dedicated workspace)
- `MAUSBOT_OPENCODE_MODEL_JSON` (exact local providerID/modelID)
- `SAQLAIN_WORKER_FACTORY=src.deployment.mausbot_worker:build_supervisor`

Use the unified factory `src.deployment.mausbot_multi_worker:build_supervisor` when enabling multiple explicitly configured specialists. Keep every `*_ENABLED` switch off until its runtime is installed and configured. Check the factory's required environment variables in source before enabling a specialist.

Acceptance:
1. The agent is configured and reports ready.
2. MausBot creates a task and exact owner/task/agent-bound approval.
3. A wrong-owner, wrong-task, expired or replayed approval is rejected.
4. The worker claims the job, renews its lease and reports a result.
5. A worker restart recovers expired leases without replaying already-claimed side effects.
6. The agent cannot read outside its mounted workspace or access unrelated secrets.

Repeat this gate separately for Hermes, Aider, OpenClaw, OpenHands and each configured MCP stdio server. An adapter class alone does not satisfy the gate.

## Gate 4 — Telegram

Configure the bot token as a runtime secret, the numeric user allowlist, and an explicit Telegram-user-to-actor mapping. Enable `TELEGRAM_MAUSBOT_ENABLED=1` only after API authentication is verified.

Register and inspect the webhook from the persistent Telegram service:

```bash
docker compose exec telegram python -m src.telegram.register_webhook
```

Test private text, task creation, approval, enqueue, status and one non-sensitive media sample. Confirm webhook secret validation, owner mapping, upload limits and local-only media routing. The background media path needs a persistent WSGI process; do not deploy it as a short-lived serverless function.

## Gate 5 — multimodal and creative workers

Enable capabilities one at a time and record a passing live test for each:
- Vision: MIME/signature validation, bounded input and correct image-grounded answer.
- Audio/ASR: representative multilingual and Hindi transcription evaluation.
- TTS/voice: voice-reference rights and consent, profile ownership, output validation and deletion test.
- Image generation: pinned ComfyUI workflow, fixed node IDs, model revision/license and private asset storage.
- Video understanding: verify supported payload format and sampled-frame/audio limits; describe sampling honestly.
- Video rendering: real FFmpeg/FFprobe and renderer, bounded duration/output, private downloads, job lease recovery and interrupted-render cleanup.

Qwen vision/Omni/ASR, MOSS-TTS, FLUX, Wan and HunyuanVideo are candidate model families, not installed services. Choose the best open-weight model per capability only after hardware, license, runtime and quality checks. Do not download or load every model at once.

## Gate 6 — operations and release

Before personal production:
- [ ] process supervisor restarts failed API and worker processes;
- [ ] health and readiness endpoints are monitored;
- [ ] queue depth, job age, retries, failures and worker heartbeats are monitored;
- [ ] CPU, RAM, VRAM, disk, upload, output and concurrency limits are configured;
- [ ] logs redact tokens, prompts and private payloads;
- [ ] backups are encrypted off-host and a restore drill passed;
- [ ] dependencies, agent CLIs, MCP servers and model revisions are pinned;
- [ ] destructive, external and privileged operations require explicit approval;
- [ ] agent containers have least-privilege mounts and network policy;
- [ ] owner isolation and restart/recovery tests pass on the actual host.

## Deployment record

Keep a private operator record with:
- repository commit SHA and CI run;
- host OS, CPU, RAM, GPU/VRAM and disk;
- service versions and container image digests;
- actor ID (not credentials);
- enabled agents and their exact runtime versions;
- model IDs, revisions, licenses, quantization and measured resource use;
- completed gate evidence, unresolved failures and rollback procedure.

## Completion definition

MausBot is production-ready only after all required gates pass on the target host and a real Telegram or web request completes through authentication, local-first planning, approval, isolated worker execution, durable result storage and one aggregated MausBot response. Until then, report the installation as development/staging and name the missing live services.