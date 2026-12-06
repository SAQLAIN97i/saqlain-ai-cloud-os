# Agent worker environment and trust boundary

## Why the worker has a separate environment

The API and Telegram containers need credentials that an agent runtime must never inherit. The Compose `agent-worker` service therefore does not load `.env` as an env file. It receives only an explicit environment allowlist for worker identity, shared store paths, enabled agent settings and the corresponding agent-runtime credentials.

The worker container must not receive:
- `SAQLAIN_API_TOKEN` or `SAQLAIN_API_CREDENTIALS_JSON`;
- `TELEGRAM_BOT_TOKEN` or `TELEGRAM_WEBHOOK_SECRET`;
- Telegram user allowlists or Telegram actor mappings;
- unrelated media/model credentials that are not part of the worker configuration.

A regression test checks this boundary in `tests/test_compose_worker_environment.py`.

## Important limitation

This is a reduction in secret exposure, not a complete per-agent sandbox. The worker process still receives the credentials configured for its enabled specialists (including the OpenCode server password and OpenClaw Gateway token in the Codespaces profile) and can access the shared SQLite/task/approval/plan data volume. Agent CLIs started as child processes may be able to inspect same-UID process metadata on a host that has not applied additional process isolation. The current unified worker is not a kernel security boundary.

Therefore:
1. The Codespaces `Dockerfile.worker` is a reviewed derived image that installs OpenCode, Hermes and OpenClaw; it is intended for a single owner, not untrusted multi-tenant workloads.
2. For other deployments, enable one reviewed specialist at a time.
3. Do not run untrusted third-party MCP servers or agent plugins in the unified worker.
4. Use a dedicated unprivileged container and workspace mount for code/browser execution; do not mount host home directories, Docker sockets, SSH keys or unrelated secrets.
5. For a multi-tenant installation, run one worker process and data root per actor. Do not treat owner IDs in application records as a substitute for OS-level isolation.
6. For stronger isolation between specialists, deploy separate per-agent worker containers with distinct service credentials and mounts. Do not enable several mutually untrusted agents in one worker merely because the registry supports them.
7. Keep model, agent and gateway endpoints private. Never expose worker, MCP or model ports publicly.

## Compose usage

The worker profile is disabled by default. The Codespaces startup script enables the local `llama.cpp` model and starts the worker only after that model is healthy. For a manual Codespaces start, use `.devcontainer/start.sh`; do not start the worker profile alone because Hermes and OpenClaw depend on the private local model endpoint.

The service reads values from the Compose interpolation environment (normally the local `.env`) and passes only explicitly named keys to the container. Review the `agent-worker.environment` block in `compose.yaml` whenever a new worker setting is introduced. Never add a blanket `env_file: .env` to this service.

The API and Telegram services continue to use `.env` because they need their own credentials. Keep that file private and out of Git.

## Release gate

Before enabling an agent, verify from inside the worker container that API and Telegram credentials are absent, only the intended agent credentials are present, the workspace mount is scoped, and the agent cannot read another tenant's files. A passing Compose syntax check alone does not prove runtime isolation.
