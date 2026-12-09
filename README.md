# Saqlain AI Cloud OS

A modular, multi-agent AI workspace designed for Telegram-first access.\n\nThe Codespaces agent worker installs the pinned ECC (Everything Claude Code) minimal adapters for Hermes and OpenCode automatically on first worker startup. ECC augments the agent harness; it is not an LLM or model API. The install can be disabled with `MAUSBOT_ECC_ENABLED=0`, or refreshed with `MAUSBOT_ECC_FORCE=1` in the worker environment. Provider sign-in, model selection, and upstream harness limitations remain separate.

[**Launch MausBot in GitHub Codespaces**](https://codespaces.new/SAQLAIN97i/saqlain-ai-cloud-os) — no personal server or local PC required (subject to the account's included Codespaces quota).

## Project direction

- **Product-level controller:** MausBot (deterministic capability router, authenticated planning and approval-first dispatch APIs, local model chat, and approval-gated OpenCode/Hermes/Aider/OpenClaw/OpenHands adapters plus a generic MCP stdio agent bridge implemented)
- **Execution runtimes:** the Codespaces worker image installs Aider, OpenCode, Hermes and OpenClaw against a local Qwen3-4B model; OpenHands remains deployment-provided until its isolated runtime is installed and validated
- **Specialist agents:** coding, research, browser, file and video workflows
- **Shared services:** task coordination, memory, files and tool adapters
- **User interface:** custom responsive web workspace
- **Remote control:** Telegram bot via `src.telegram.wsgi:application` (allowlisted MausBot commands, approval-first agent dispatch and local text chat; multimodal analysis requires an explicitly provisioned local inference runtime such as the optional LocalAI profile)
- **Deployment topology:** MausBot Core and its Aider/OpenCode/Hermes/OpenClaw worker runtimes run together in an on-demand Codespace; the local Qwen3-4B model is CPU-only. Telegram webhooks work only while the Codespace is active, so this is not a 24/7 service. GPU model inference and high-end media generation require compatible private compute.

## Architecture decisions

- [MausBot central multi-agent control plane](docs/MAUSBOT_CONTROL_PLANE.md)
- [MausBot production readiness and deployment gates](docs/MAUSBOT_PRODUCTION_READINESS.md)
- [MausBot host deployment checklist and acceptance gates](docs/MAUSBOT_HOST_DEPLOYMENT_CHECKLIST.md)
- [Free cloud workspace without a personal server](docs/FREE_CLOUD_WORKSPACE.md)
- [Agent worker environment and trust boundary](docs/WORKER_SECURITY_BOUNDARY.md)
- [Hermes MCP workspace setup](docs/HERMES_MCP_SETUP.md)
- [Telegram MausBot control](docs/TELEGRAM_MAUSBOT.md)
- [Docker deployment template](docs/DOCKER_DEPLOYMENT.md)

## Architecture principles

1. Keep the orchestrator and specialist agents loosely coupled.
2. Connect tools through documented interfaces such as MCP, ACP or explicit APIs where supported.
3. Do not assume every agent supports every protocol; use adapters where needed.
4. Keep secrets out of Git. Never commit bot tokens, API keys or passwords.
5. Treat terminal execution and browser automation as privileged capabilities.
6. Make backend and compute requirements explicit; GitHub stores source code but does not provide a persistent agent runtime.

## Implemented

- Telegram update handler with user allowlisting.
- Telegram-to-MausBot text commands and private webhook validation; multimodal analysis routing is implemented but vision/ASR/audio model services are deployment-dependent and are not included in the free Codespaces profile.
- Telegram webhook request validation.
- Environment-based Telegram configuration.
- JSON-backed task metadata store.
- Authenticated, dependency-free WSGI workspace API with human approval decisions and gated task-to-agent assignment.
- Multi-actor bearer credential identity foundation and owner-scoped task, approval, agent registry and job-monitoring APIs; worker agent resolution follows job ownership. MCP tools now scope operations to a server-configured SAQLAIN_ACTOR_ID; process-level identity is not end-user MCP authentication.
- MCP task tools compatible with Hermes' documented MCP client.
- MCP read access to the agent registry and safe creation/listing of human-approval requests (approval decisions are intentionally excluded).
- Owner-scoped persistent workspace memory store with save, substring search, list and delete tools exposed through MCP.
- Private-root workspace text-file storage with per-owner isolation, opaque IDs, bounded UTF-8 content and MCP save/list/read/delete tools.
- Injectable task-dispatch prototype with agent readiness checks and adapter-failure handling; dedicated approval-gated OpenCode HTTP, Hermes CLI, Aider CLI, OpenClaw Gateway, OpenHands CLI and configurable MCP stdio worker adapters are included, while other agent adapters remain deployment-provided.
- Persistent single-process queue operations with worker leases, heartbeats, retry limits and expired-lease recovery.
- Transactional SQLite job queue connected to authenticated task API and MCP enqueue/list tools, with one active job per task.
- Synchronous queue worker framework with lease heartbeats, agent readiness checks, explicitly injected adapters, adapter-filtered atomic job claims, retry-aware acknowledgements, and optional task lifecycle synchronization; dedicated workers leave unrelated agent jobs untouched.
- In-process polling supervisor with idle backoff, graceful stop, bounded runs and basic health counters.
- Standalone worker process entrypoint (`python -m src.jobs.worker_service`) with trusted factory injection, SIGINT/SIGTERM graceful-stop handling and fail-fast startup validation; real adapters remain deployment-provided.
- Dockerfile and Compose deployment template for the authenticated workspace API, Telegram webhook and opt-in unified agent-worker process; agent CLIs and model services remain separately installed and pinned.
- Authenticated worker health and queue summary API with redacted recent-job metadata.
- Persistent specialist-agent registry and approval-request lifecycle stores.
- Responsive web workspace with server-backed task CRUD integration and a polling cloud-runtime monitor panel (secure backend session/proxy still required).
- Controlled browser controller and MCP tools for HTTPS navigation, bounded page reading, selector-based click/fill, and fail-closed behavior until a trusted browser runtime is injected.
- Coding workspace foundation with bounded source inspection, path/symlink restrictions and review-only unified-diff proposals; no file writes or code execution.
- Owner-scoped video storyboard store and MCP tools with scene narration, visual prompts, aspect ratios, duration totals and opaque asset references; authenticated REST CRUD and dashboard scene editor with per-scene Voicebox voice assignment.
- Optional file-based FFmpeg video sampling materializes owner-checked uploads in bounded chunks, extracts timestamped keyframes and a short audio excerpt, and avoids buffering the original large video into RAM; disabled by default.
- Private media asset manager with owner isolation, opaque IDs, authenticated raw streaming uploads, MIME/signature checks, SHA-256 integrity verification, private image previews and byte-range rendered-video playback; no public asset URLs or CDN. See [streaming media upload docs](docs/MEDIA_UPLOADS.md).
- Bounded video render orchestration contract connected to owner-scoped SQLite render jobs, private MP4/WebM output storage, SHA-256 verification and MCP enqueue/output-metadata tools; authenticated storyboard CRUD, per-scene voice editor, guarded render enqueue, job monitoring and private export downloads; a trusted renderer remains injectable and no rendering runtime is bundled.
- Provider-neutral multimodal perception contracts and capability-aware routing for owner-scoped image, audio/transcription and uploaded-video analysis; the authenticated workspace API and dashboard can run local analysis when enabled, and remote media sharing remains disabled by default.
- Dashboard Analyze controls call the authenticated workspace API for image descriptions, speech transcription, sound understanding and video summaries; local model servers remain opt-in and must be deployed separately.
- Local OpenAI-compatible vision, Qwen3-Omni multimodal, Qwen3-ASR and MOSS-TTS adapters for separately hosted open-weight models; MOSS-TTS has an owner-aware shared storyboard-renderer adapter with persistent voice-library lookup and FFmpeg speech-speed processing.
- Optional LocalAI v5.0.0 Compose profile with private internal networking, persistent model/backend volumes, owner-scoped chat registration, multimodal vision/ASR/Omni routing and OpenAI-compatible storyboard image generation; models remain opt-in and must be installed and capability-checked individually.
- Local ComfyUI image generation via a deployment-owned FLUX workflow, with a dashboard scene action, queued per-scene generation, validated private asset storage and atomic storyboard attachment; image generation is disabled by default.
- Hermes MCP tools for listing configured models and analysing owned image, audio and uploaded-video assets; local model services remain opt-in.
- Persistent owner-scoped voice library with reference-audio cloning profiles, Hermes tools to create/list/delete voices, storyboard voice assignment, and dashboard upload/list/delete controls. No model weights or inference server are bundled.
- MausBot bounded dependency-aware workflows (up to 12 steps) with atomic parent/child plan persistence, topological ordering, approval/readiness preflight, serial specialist execution and aggregated results; public API currently exposes dry-run planning and owner-scoped plan status only.
- MausBot control engine with persistent owner-scoped agent/model registries, capability routing, local-first model selection, explicit remote-data consent and approval-aware plans.
- Authenticated MausBot catalog, registry and dry-run planning endpoints, approval-first task dispatch to configured agents, plus local OpenAI-compatible chat routing through registered model endpoints.
- Unified MausBot multi-agent worker factory that combines all explicitly enabled OpenCode, Hermes, Aider, OpenClaw, OpenHands and MCP stdio specialists behind one tenant-scoped lease queue and approval gate.
- A generic OpenAI-compatible local chat adapter for Ollama, vLLM, LM Studio, llama.cpp and other compatible model servers.
- A loopback-only OpenCode HTTP adapter and dedicated lease-aware worker factory with fixed trusted workspace configuration, an explicit local-model provider allowlist and one-time owner-bound approval consumption before each queued coding task.
- Integration catalog metadata for OpenCode, OpenHands, Aider, Cline, Continue, Hermes, OpenClaw and multiple model families; catalog entries are not installed integrations.
- Automated unit tests through GitHub Actions.

## Planned milestones

- [x] Build responsive workspace UI (local demo preview)
- [x] Add a tested in-process task-dispatch boundary (real adapters pending)
- [x] Add persistent lease-based queue and retry/recovery operations
- [x] Connect task API and MCP tools to the SQLite job queue
- [x] Add constrained injectable queue worker framework
- [x] Synchronize workspace task status from worker job outcomes (best-effort across JSON and SQLite stores; transactional reconciliation pending)
- [x] Add a polling worker supervisor with graceful shutdown and health counters (process manager and deployment still pending)
- [x] Expose authenticated worker health and queue monitoring endpoints
- [x] Add dashboard runtime monitor UI for worker state, queue totals and recent jobs (backend session/proxy pending)
- [x] Connect dashboard task loading, creation and status updates to the authenticated task API (session/proxy deployment and multi-user authorization pending)
- [x] Add provider-neutral multimodal perception contracts, capability routing and image/audio/video orchestration
- [x] Add local OpenAI-compatible vision, Qwen3-Omni multimodal, Hindi ASR and MOSS-TTS synthesis adapters (inference servers and model weights must be deployed separately)
- [x] Add an optional private LocalAI inference profile and OpenAI-compatible storyboard image-generation adapter; live model inference still requires installing compatible model weights
- [x] Expose owner-scoped image, audio, transcription and video perception tools through Hermes MCP
- [x] Expose authenticated multimodal analysis endpoints and dashboard controls for private media assets
- [x] Add persistent multi-voice library and Hermes MCP tools for voice creation, listing, deletion and storyboard voice assignment
- [ ] Deploy and validate the selected local inference servers on a private GPU worker, including ComfyUI with a reviewed FLUX.1-schnell workflow
- [x] Add a reference persistent video worker factory with shared Voice Library and adapter-filtered queue claims
- [x] Add opt-in local ComfyUI image generation and queued storyboard scene-image attachment (ComfyUI/FLUX deployment remains host-managed)
- [x] Connect the dashboard Voice Library UI to the persistent MOSS voice library API
- [ ] Deploy the local MOSS-TTS service and connect the configured voice library to a live storyboard render worker
- [ ] Benchmark and pin Qwen3-Omni, Molmo2, Qwen3-ASR and MOSS-TTS per capability after hardware/license/quality validation
- [x] Add MausBot deterministic control engine, persistent agent/model registries and authenticated dry-run planning API (live adapter execution pending)
- [x] Add OpenCode HTTP adapter and approval-gated queue worker (live OpenCode server still requires host installation and validation)
- [x] Implement approval-gated Hermes CLI adapter and worker (live Hermes/model host validation pending)
- [x] Implement approval-gated Aider CLI adapter and worker (live Aider/model host validation pending)
- [x] Implement approval-gated OpenClaw Gateway adapter and worker (live Gateway validation pending)
- [x] Implement approval-gated OpenHands CLI adapter and worker (live CLI/model host validation pending)
- [x] Add generic approval-gated MCP stdio adapter for third-party agent servers
- [x] Implement approval-gated execution adapters for OpenHands, OpenClaw, Aider and other selected agents (live host/runtime validation remains separate)
- [ ] Validate Hermes execution against the live local model and approved MausBot queue
- [ ] Verify the MCP workspace adapter against a live Hermes process
- [x] Add foundational agent registry and approval records (execution/auth integration still pending)
- [x] Add authenticated single-actor approval API and gated agent assignment (production identity/dispatch still pending)
- [x] Enforce actor ownership for task, approval, agent registry and job-monitoring HTTP API operations (internal MCP tenant context pending)
- [x] Scope MCP task, agent, approval and job tools to a server-configured tenant identity (separate process per tenant required)
- [x] Add owner-scoped persistent workspace memory store and MCP tools (explicit notes; substring search)
- [x] Add managed text-file storage with per-owner metadata, opaque IDs and safe MCP access
- [x] Add browser policy/controller and MCP adapter contract (live browser runtime still pending)
- [x] Add read-only coding inspection and review-only diff proposal MCP tools (apply/execute integration pending)
- [x] Add validated video storyboard planning and owner-scoped MCP tools
- [x] Add private owner-scoped media asset storage and MCP tools (cloud object storage, generation and rendering adapters pending)
- [x] Add bounded video render orchestration contract and fake-renderer tests (real Remotion/FFmpeg adapter and deployment pending)
- [x] Connect video render jobs to SQLite queue and private owner-scoped output storage (real Remotion/FFmpeg adapter pending)
- [x] Expose owner-scoped video render queue and output metadata through MCP (worker/runtime registration pending)
- [ ] Connect Telegram bot to a deployed backend
- [ ] Evaluate Telegram Serverless deployment compatibility

## Local ComfyUI setup

The optional FLUX.1-schnell storyboard image generator requires a trusted local ComfyUI API workflow. Follow the [ComfyUI deployment runbook](docs/COMFYUI_DEPLOYMENT.md) for installation, workflow export, node-ID configuration and loopback-only networking.

## Architecture decisions

- [MausBot central multi-agent control plane](docs/MAUSBOT_CONTROL_PLANE.md)
- [Hermes orchestrator evaluation decision](docs/ADR-001-hermes-orchestrator.md)

## Important limitation

The task API and task store are code components, not a deployed cloud service. The web UI is wired to the authenticated task and monitoring API through same-origin routes, but it cannot connect until a secure session/proxy and backend are deployed. No live OpenCode server or Hermes CLI/model host, browser automation, or real video rendering service is deployed yet. Both OpenCode and Hermes adapters are implemented and approval-gated, but remain disabled until trusted worker hosts and local runtimes are configured. The render contract is tested with a fake adapter only. A persistent runtime and secure deployment endpoint are still required.
