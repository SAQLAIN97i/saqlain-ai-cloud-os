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

This repository includes injectable local model adapters (vision, Qwen3-Omni, ASR and MOSS-TTS) and an FFmpeg storyboard renderer with synchronized narration and owner-scoped persistent voice profiles. No model weights, inference servers, Hermes process or persistent production worker are deployed. The runner deliberately refuses to start without a trusted factory; it does not mark queued jobs complete, execute arbitrary shell commands, or pretend that Hermes is connected. A deployment-owned factory must assemble the adapters, queue, stores and worker after runtime/security validation.

Run tests with:

    python -m unittest tests.test_worker_runner tests.test_worker_supervisor tests.test_job_worker -v

A separate HTTP/API process and a separate worker process are recommended.
Do not run multiple SQLite workers against network filesystems unless SQLite
locking and durability semantics have been verified for that storage provider.
