# Telegram MausBot control

The Telegram webhook can now expose MausBot commands when explicitly enabled. The default webhook behavior remains the existing connection acknowledgement.

## Enable it

Set:
- TELEGRAM_BOT_TOKEN
- TELEGRAM_WEBHOOK_SECRET
- TELEGRAM_ALLOWED_USER_IDS (comma-separated numeric Telegram user IDs)
- TELEGRAM_MAUSBOT_ENABLED=1
- SAQLAIN_ACTOR_ID for a single-owner deployment, or TELEGRAM_ACTOR_MAP_JSON for explicit per-user owner mapping
- SAQLAIN_DATA_DIR and the same optional store paths used by the workspace API and workers, including MAUSBOT_PLAN_STORE_PATH

Example multi-user mapping:

```dotenv
TELEGRAM_MAUSBOT_ENABLED=1
TELEGRAM_ALLOWED_USER_IDS=123456789,987654321
TELEGRAM_ACTOR_MAP_JSON={"123456789":"user:alice","987654321":"user:bob"}
```

Every allowed Telegram user must map to exactly one owner ID. These IDs must match the authenticated workspace API and the dedicated agent worker's SAQLAIN_ACTOR_ID. The owner mapping is server configuration; a Telegram message cannot choose its owner.

The deployment factory creates the same owner-scoped MausBot registry, durable SQLite plan store, task store, agent registry, SQLite queue and approval store used by the workspace API and workers. Keep the data directory and all configured store paths identical across these processes. Use the unified worker factory `src.deployment.mausbot_multi_worker:build_supervisor` to host every explicitly enabled specialist behind one shared queue; run one process per actor and use unique worker IDs when scaling.

## Commands

- `/help` — list commands.
- `/chat <text>` — chat with a registered local model. Remote models are not selected automatically.
- Send a photo, voice note/audio, video, animation or supported media document to analyze it with the local vision, ASR or Omni provider. A caption is used as the analysis prompt.
- `/task <text>` — plan a general task and create a human approval request.
- `/delegate <agent_id> <text>` — route a task to any registered executable agent, including configured MCP stdio agents.
- `/code <text>` — plan a coding task for Aider.
- `/opencode <text>` — plan a coding task for OpenCode.
- `/openclaw <text>` — plan a general task for OpenClaw.
- `/openhands <text>` — plan a coding task for OpenHands.
- `/agents` — list owner-scoped agents and readiness.
- `/models` — list owner-scoped model registrations.
- `/approvals` — list your pending approval requests.
- `/approve <approval_id>` — approve your pending task request.
- `/reject <approval_id>` — reject your pending task request.
- `/enqueue <task_id> <approval_id>` — enqueue an approved task.
- `/status <task_id>` — check task status.

Current executable adapters include OpenCode, Hermes, Aider, OpenClaw, OpenHands and the configurable MCP stdio adapter. The dedicated worker must be configured and report state configured/online before dispatch. Other catalog agents are not executable yet.

## Approval flow

A `/task` or `/code` request creates a task and a pending approval; it does not start an agent. Review the task, then send `/approve <approval_id>`. Finally send `/enqueue <task_id> <approval_id>`. The bot verifies owner, task ID, agent assignment, worker readiness and exact approval summary. The worker consumes the approval once before execution. The approved queue payload carries the MausBot plan ID; the unified worker atomically claims it and marks the plan completed or failed. A worker crash after claim leaves it running for operator recovery and is not automatically replayed.

MCP cannot approve its own requests. Telegram authorization is based on Telegram's numeric sender ID plus the server-side owner map; the webhook secret is checked before parsing the update.

## Deployment and security

- Keep TELEGRAM_MAUSBOT_ENABLED=0 until the stores, agents and local models are configured.
- After HTTPS ingress and DNS are working, register and verify the webhook from the Telegram container with `docker compose exec telegram python -m src.telegram.register_webhook`. The command reads DOMAIN, TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET from the environment, calls Telegram's setWebhook/getWebhookInfo methods, and never prints the bot token or secret. Terminate HTTPS at a trusted host.
- Do not expose the worker queue, MCP stdio server, OpenCode server or local model ports publicly.
- The unified worker container is not a per-agent kernel sandbox. For code-execution and browser agents, use dedicated unprivileged runtime sandboxes with restricted workspace and network access; the adapters themselves do not implement kernel isolation.
- Hermes still reads its trusted local MCP/skill configuration; review those integrations separately.
- Telegram accepts private-chat text commands plus supported photo, audio/voice, animation, video and media-document uploads. Media is fetched only from the fixed Telegram Bot API host, stored in the owner-scoped private media store, and analyzed with allow_remote=false. No public media URL is created. By default, analysis runs in a bounded background thread so the webhook can acknowledge quickly. Enable the local Qwen3-VL, Qwen3-ASR and/or Qwen3-Omni provider as appropriate.
- The default media limit is 20 MB (TELEGRAM_MEDIA_MAX_BYTES can be configured up to 100 MB where the Telegram Bot API deployment permits it); TELEGRAM_MEDIA_MAX_CONCURRENT controls background concurrency (1–8). When `SAQLAIN_VIDEO_EXTRACTOR_ENABLED=1` and trusted FFmpeg/FFprobe are installed, large video uploads can use bounded-memory timestamped frame/audio sampling; otherwise the configured native video path is used. Large/long video requests remain subject to the selected model server's context and request limits. Background-thread processing requires a persistent WSGI process and is not durable across a process crash/restart; use a persistent host, not a short-lived serverless function, for this mode. TELEGRAM_MEDIA_BACKGROUND=0 switches to synchronous processing, which can exceed Telegram's webhook timeout.
- If local chat inference is unavailable, /chat returns an explicit error rather than fabricating a response.

The WSGI callable remains available at `src.telegram.wsgi:application`. Health checks remain available at `/health`; readiness reports configuration/initialization status at `/ready`.
