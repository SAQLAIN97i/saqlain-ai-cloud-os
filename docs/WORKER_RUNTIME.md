# Worker process runtime

## What this adds

Run the existing polling supervisor as a dedicated operating-system process:

    SAQLAIN_WORKER_FACTORY=deployment.worker:build_supervisor python -m src.jobs.runner

The configured factory must be trusted deployment-owned Python code and must
return a src.jobs.supervisor.WorkerSupervisor. It is responsible for
constructing the SQLite queue, agent registry, task store and explicitly
injected job adapters using persistent paths and validated configuration.

The factory module is imported as Python code. Never derive its value from a
Telegram message, task payload, dashboard request or other user-controlled
input. Keep credentials in the host's secret/environment manager, not Git.

## Lifecycle

- SIGINT and SIGTERM request the supervisor's graceful stop.
- The supervisor finishes its current adapter call before stopping; it does
  not forcibly terminate an active render or agent operation.
- The process exits non-zero when configuration/import/factory startup fails.
- Logs are written to stderr and do not include environment values or secrets.
- The process manager/container platform should restart a crashed worker and
  mount persistent storage for SQLite and workspace assets.

## Current integration boundary

This repository includes injectable local model adapters (vision, Qwen3-Omni, ASR and MOSS-TTS) and an FFmpeg storyboard renderer with synchronized narration and owner-scoped persistent voice profiles. No model weights, inference servers, Hermes binary or persistent production worker are deployed. The repository now includes approval-gated OpenCode, Hermes and Aider worker factories, but both remain disabled until their trusted runtimes, local model servers and isolated containers are configured. The runner deliberately refuses to start without a trusted factory. A deployment-owned factory must assemble the adapters, queue, stores and worker after runtime/security validation.

Run tests with:

    python -m unittest tests.test_worker_runner tests.test_worker_supervisor tests.test_job_worker -v

A separate HTTP/API process and a separate worker process are recommended.
Do not run multiple SQLite workers against network filesystems unless SQLite
locking and durability semantics have been verified for that storage provider.


See [COMFYUI_DEPLOYMENT.md](COMFYUI_DEPLOYMENT.md) for the complete ComfyUI + FLUX workflow setup, API node mapping and secure network configuration.

## Reference video worker factory

A trusted reference factory is included at `src.deployment.video_worker:build_supervisor`. It assembles the persistent SQLite queue, owner-scoped project/media/output stores, FFmpeg renderer, optional MOSS-TTS adapter, and polling supervisor. It only injects the reserved `video-renderer` adapter; the queue claim API filters jobs to each worker's injected adapter IDs so this dedicated process does not consume research/coding/browser jobs.

Example on a persistent Linux worker host:

```sh
export SAQLAIN_DATA_DIR=/var/lib/saqlain-ai-cloud-os
export SAQLAIN_WORKER_FACTORY=src.deployment.video_worker:build_supervisor
# Optional: only after SGLang-Omni is installed and listening on loopback.
export SAQLAIN_TTS_ENABLED=1
# Optional: only after ComfyUI and a reviewed API-format workflow are installed.
export SAQLAIN_IMAGE_ENABLED=1
export SAQLAIN_IMAGE_WORKFLOW_PATH=/etc/saqlain/comfyui-api-workflow.json
export SAQLAIN_IMAGE_PROMPT_NODE_ID=6
python -m src.jobs.runner
```

The API/MCP process must use the same absolute paths for `JOB_QUEUE_PATH`, `VIDEO_PROJECTS_PATH`, `MEDIA_ASSETS_ROOT`, `RENDER_OUTPUTS_ROOT` and `VOICE_LIBRARY_PATH`. The worker factory sets defaults under `SAQLAIN_DATA_DIR`; override those paths only when the API process is configured to use the identical locations. Each worker claims only jobs whose agent IDs match its injected adapter set, so a dedicated video worker leaves research, coding and browser jobs untouched. The directory is restricted to the service account on POSIX systems. The default 3600-second lease exceeds the MOSS-TTS adapter's maximum single-request timeout; long FFmpeg and ComfyUI jobs renew the lease through heartbeats. FFmpeg, SGLang-Omni, ComfyUI, model weights, GPU drivers and a process manager remain host-installed prerequisites. ComfyUI's workflow file and node IDs are trusted deployment configuration; never accept them from a Telegram or MCP request. This factory is code, not a deployed worker.
