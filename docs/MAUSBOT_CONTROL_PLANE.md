# MausBot — central multi-agent control plane

## Decision

**MausBot is the product-level coordinator and the single front door for every agent.** Telegram, the web workspace and future voice interfaces send requests to MausBot. MausBot owns task intake, intent classification, planning, agent selection, delegation, progress aggregation, approval gates and the final response.

**Hermes Agent is an execution/orchestration runtime behind MausBot, not a competing user-facing bot.** Use Hermes native tools and subagents where they pass compatibility and security checks. MausBot remains the stable control plane so the runtime can be upgraded or replaced without changing the user experience.

This distinction preserves the chosen Hermes integration while satisfying the requirement that MausBot controls the agents.

## Logical topology

```text
Android / Telegram / Web / Voice
              |
         MausBot Gateway
   auth • sessions • multimodal intake
              |
       MausBot Coordinator
 intent • planner • policy • router
              |
      Agent Registry + Queue
       /      |       \
  Hermes   Specialist  External
  runtime  adapters    agents
       \      |       /
        Result aggregator
              |
     approval / audit layer
              |
   task state • memory • files
              |
        User response
```

The diagram is logical. The repository currently contains foundations and injectable adapters; it does not mean these processes are deployed or connected.

## Responsibilities

### 1. MausBot Gateway
- Accept Telegram webhook updates and authenticated workspace requests.
- Resolve the caller to a stable owner/actor identity before reading or writing tasks, memory, files or media.
- Normalize text, images, audio and video into a common request envelope.
- Enforce request size, MIME, rate and session limits.
- Return task IDs immediately for long-running work and stream/poll progress where the interface supports it.

### 2. MausBot Coordinator
- Convert a user request into a typed plan with one or more steps.
- Select agents by declared capability, health, policy, cost/latency metadata and current load—not by hard-coded names alone.
- Decide whether steps can run in parallel or require dependencies.
- Delegate through a capability adapter: native Hermes tool/subagent, MCP server, documented API, or isolated worker adapter.
- Track every child job and aggregate results into one coherent answer.
- Retry transient failures within a bounded policy; never retry destructive actions blindly.
- Ask for approval before privileged operations and pause the plan until approval is recorded.

### 3. Agent Registry
Each registered agent must declare:
- Stable agent ID and human-readable name.
- Capabilities and supported input/output schemas.
- Adapter type and configured endpoint/runtime reference (secrets are external).
- Health/readiness, concurrency and timeout limits.
- Data policy (local-only or remote) and allowed owner scope.
- Required approval level and allowed operation classes.
- Version, license/source URL and last compatibility check.

An agent is not dispatchable merely because it exists in the registry. It must be enabled, healthy, authorized for the owner and compatible with the requested capability.

### 4. Execution adapters
Prefer the least-complex verified integration:
1. Hermes native tool or subagent when it already provides the capability.
2. MCP when the specialist exposes a tested MCP server.
3. A documented HTTP/API adapter when that is the actual supported interface.
4. An isolated subprocess/container adapter only on a trusted persistent worker.

Do not assume an agent supports MCP, ACP or A2A without checking its upstream documentation and running a contract test. Do not duplicate browser, terminal, file or memory tools already provided by the selected Hermes runtime unless a measured gap requires it.

### 5. Result aggregation
- Validate each agent result against its declared output schema.
- Preserve provenance: agent ID, model/provider, timestamps, warnings and artifact IDs.
- Keep private media and files as owner-scoped opaque references, not public URLs.
- Distinguish completed, partial, failed and waiting-for-approval results.
- MausBot writes the user-facing final response; specialists do not independently message the user unless the plan explicitly authorizes it.

## Verified OpenCode execution adapter

The repository now includes a loopback-only OpenCode HTTP adapter and a queue-worker bridge:
- It creates a session at the configured trusted project directory, submits a prompt through OpenCode's session API, waits for completion, then reads assistant text.
- The server URL, workspace directory and model selection are deployment configuration only. A job payload cannot override the endpoint, project directory, selected agent or selected model. The worker requires an explicit model whose provider ID is in the local-provider allowlist; remote model providers are rejected by default.
- HTTP redirects and environment proxies are disabled; response size and request timeout are bounded. Optional OpenCode HTTP Basic auth uses the fixed upstream username `opencode` and reads the password only from the worker secret environment.
- The dedicated worker uses the existing SQLite lease queue and renews the lease while OpenCode is working.
- Every OpenCode queue job requires a one-time, owner-bound approval with action `execute_task` and exact summary `Execute task <task-id> with agent opencode`. The worker atomically consumes that approval before contacting OpenCode. Reuse, wrong-owner and mismatched-task approvals fail closed.
- OpenCode is not started by this application. The host must install it, start `opencode serve` bound to loopback, and restrict its project/workspace permissions. The adapter itself is not a kernel sandbox; run the OpenCode server and worker in an isolated unprivileged container with only the selected project mounted.

Official upstream references: [OpenCode API](https://opencode.ai/docs/build/api) and [OpenCode server authentication](https://opencode.ai/docs/cli/web). The session wait route is currently documented as experimental, so the adapter isolates that call and should be revalidated when OpenCode changes its API.

### Dedicated worker setup

Set `MAUSBOT_OPENCODE_ENABLED=1`, `SAQLAIN_ACTOR_ID`, `MAUSBOT_OPENCODE_WORKSPACE_DIR` and the optional local server/agent settings (the model JSON is required and must use an allowlisted local provider) in the trusted worker environment. Start the process with `SAQLAIN_WORKER_FACTORY=src.deployment.mausbot_worker:build_supervisor`. Run a separate worker process per actor because the existing task/queue runtime is tenant-scoped per process.

To authorize a task, create an approval using action `execute_task` and the exact summary above, approve it through the authenticated decision endpoint, then include its `approval_id` when enqueueing the assigned task. The MCP enqueue tool accepts the same approval ID. An approval is consumed once at worker execution, not merely when the job is queued.

## Generic MCP stdio agent adapter

MausBot can now connect a trusted external agent through a generic MCP stdio tool adapter:
- Launches one explicitly configured executable with a fixed argument list and `shell=False`.
- Performs MCP initialize, tool discovery and a configured `tools/call`; the task text is mapped to a configured prompt argument and optional static JSON arguments.
- Uses a bounded protocol line, output size and timeout; it terminates the MCP process after the task.
- Registers the agent with protocol `mcp-stdio`, so the common capability router and approval-first dispatch can target arbitrary safe agent IDs.
- Requires the same exact owner-bound task approval before queue execution.
- The server command, tool name, arguments, environment and capabilities are deployment-owned. A task payload cannot select a command, tool or environment variable.

This enables integrations for frameworks such as CrewAI, LangGraph, AutoGen or custom agents **only when they expose an MCP server with a task-execution tool**; it does not install or automatically discover those frameworks. Run each MCP server in an isolated unprivileged container with only the required mounts and secrets. MCP tools can have broad side effects, so review the configured server and tool schema before enabling it.

Official upstream reference: [Model Context Protocol](https://modelcontextprotocol.io/specification/2025-06-18).

## OpenHands CLI agent adapter

MausBot includes a local OpenHands CLI adapter:
- Runs `openhands --headless -t <task> --override-with-envs` in a fixed workspace directory.
- Supplies `LLM_MODEL`, `LLM_BASE_URL` and `LLM_API_KEY` through an explicit worker environment; the model endpoint must be loopback HTTP.
- Uses no shell in the adapter process, bounds timeout/output and requires exact owner-bound approval: `Execute task <task-id> with agent openhands`.
- The CLI's own MCP configuration and tools must be reviewed and mounted from trusted configuration. The task text is passed as a CLI argument and may be visible to same-user process inspection; do not include secrets in prompts.
- The worker is disabled by default and requires the standalone OpenHands CLI binary, a local model server and an isolated unprivileged container. The adapter is not a kernel sandbox.

Official upstream reference: [OpenHands CLI](https://github.com/OpenHands/OpenHands-CLI).

## OpenClaw Gateway agent adapter

MausBot includes an OpenClaw Gateway adapter using its OpenAI-compatible `POST /v1/chat/completions` endpoint:
- Calls a fixed loopback-only Gateway URL with a bearer token held in worker environment.
- Requires a dedicated least-privilege OpenClaw agent (for example `mausbot`) and routes to it through `x-openclaw-agent-id` and keeps a stable owner/task-specific session key.
- Uses bounded request/response sizes, a timeout, no environment proxy and no redirects.
- Requires the same exact owner-bound approval as other agents: `Execute task <task-id> with agent openclaw`.
- The worker is disabled by default. Enable the OpenAI-compatible Chat Completions endpoint in OpenClaw and keep the Gateway on loopback/private ingress.

**Security warning:** OpenClaw documents that a valid Gateway bearer token grants full operator access, not a narrow chat-only scope. Treat `MAUSBOT_OPENCLAW_API_TOKEN` as a privileged secret, keep it only in the isolated worker environment, and restrict the dedicated agent's configured tools/permissions. Do not point MausBot at an unrestricted `main` agent. The adapter does not sandbox OpenClaw.

Official upstream reference: [OpenClaw OpenAI Chat Completions API](https://docs.openclaw.ai/gateway/openai-http-api).

## Aider local coding adapter

MausBot includes an Aider CLI adapter for local OpenAI-compatible model servers:
- Runs Aider in one-shot `--message-file` mode with a fixed workspace, model and loopback HTTP endpoint.
- Uses a temporary mode-0600 prompt file, no shell invocation, no auto-commits, no automatic lint/test, no interactive confirmation bypass and no user/repository config or .env loading.
- Uses `--subtree-only` to keep the coding scope within the configured workspace subtree.
- Reads the optional local model-server key from the worker process environment; it is never passed as a command-line argument.
- Requires the same exact owner-bound approval as other coding agents: `Execute task <task-id> with agent aider`.
- In the Codespaces worker image, Aider CLI v0.86.0 is installed in a dedicated Python virtual environment and its adapter is enabled against the private llama.cpp endpoint. Other deployments must install and pin Aider separately. The worker still requires a local OpenAI-compatible model server and an isolated unprivileged container. The adapter is not a kernel sandbox.

Official upstream references: [Aider scripting](https://aider.chat/docs/scripting.html) and [Aider options reference](https://aider.chat/docs/config/options.html).

## Hermes Agent runtime adapter

MausBot includes a local Hermes CLI adapter:
- Runs `hermes chat --oneshot --quiet --query-file -` with a fixed executable, working directory, model and provider.
- Accepts only the local `lmstudio` provider or a `custom` provider whose endpoint is loopback HTTP. Remote provider names are rejected by default.
- Uses no shell, passes the prompt over stdin, bounds timeout/output and runs with an explicit environment allowlist. An optional local model-server key is passed through the Hermes process environment, never command-line arguments.
- Never passes `--yolo`. The queue requires a one-time owner-bound approval with exact summary `Execute task <task-id> with agent hermes`; the worker consumes it before execution.
- The worker is disabled by default and requires Hermes CLI installed on the trusted host, a local model configured in Hermes and a restricted project directory. For a single process that hosts all enabled agents, use `src.deployment.mausbot_multi_worker:build_supervisor`; it builds one shared lease-aware worker with one adapter per configured specialist and keeps the same per-agent approval contract. The adapter sets the working directory but does not provide a kernel sandbox; run the worker in a dedicated unprivileged container with only its data directory and selected project mounted. Do not run untrusted agent jobs directly on the host.
- Uses the existing lease queue and renews the lease during long agent runs.
- Hermes still reads trusted local configuration for tools, skills and MCP servers. Keep that configuration restricted to trusted integrations; task approval authorizes the selected task, not every third-party connector configured inside Hermes.

Official upstream references: [Hermes CLI commands](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/reference/cli-commands.md) and [Hermes native MCP client](https://github.com/NousResearch/hermes-agent/blob/main/skills/autonomous-ai-agents/hermes-agent/references/native-mcp.md).

Set `MAUSBOT_HERMES_ENABLED=1`, `SAQLAIN_ACTOR_ID`, `MAUSBOT_HERMES_WORKSPACE_DIR`, `MAUSBOT_HERMES_PROVIDER=custom`, a loopback `MAUSBOT_HERMES_BASE_URL` and `MAUSBOT_HERMES_MODEL`; then use `SAQLAIN_WORKER_FACTORY=src.deployment.hermes_worker:build_supervisor`. Run one worker per actor/tenant. Queue jobs must carry the matching approval ID.

## OpenAI-compatible local model runtime

MausBot can now call registered text models through the generic `/v1/chat/completions` interface:
- Ollama, vLLM, LM Studio, llama.cpp and other compatible local servers can be registered with a loopback endpoint and model ID.
- The coordinator selects a model by required capabilities, owner scope, priority and data policy, then invokes the local adapter.
- The authenticated `POST /mausbot/chat` endpoint accepts role/content messages and returns the selected model and response.
- Local endpoints must use HTTP loopback. Redirects and environment proxies are disabled; request/response sizes and timeouts are bounded.
- Remote model adapters are not created automatically. A deployment must inject a trusted remote adapter, and the caller must explicitly opt in for each request; private data is never routed to remote providers.
- This adapter is text-chat only. Image, audio and video continue through the dedicated multimodal perception pipeline.

No model weights or inference server are bundled. The API returns a clear provider error when a registered local endpoint is unavailable.

## Multimodal routing

MausBot accepts text, images, audio and video, then routes by capability:
- Image/document understanding: configured local vision provider (Qwen3-VL candidate).
- General audio/video/image perception: Qwen3-Omni candidate.
- Hindi speech recognition: Qwen3-ASR.
- Natural speech generation and per-scene voice cloning: MOSS-TTS.
- Storyboard image generation: ComfyUI with a reviewed FLUX.1-schnell workflow.
- Video rendering: the injected renderer/FFmpeg worker.

These are adapter/model choices already represented in the codebase, not proof that model servers or weights are installed. Keep local inference as the default; remote media transmission requires explicit user consent. Select the best model per capability only after checking current license, runtime compatibility, hardware and measured quality.

## Task envelope

Every MausBot plan and child job should carry:
- `task_id`, `parent_task_id`, `owner_id`, `session_id`
- `requested_capabilities`, `input_refs`, `output_schema`
- `agent_id`, `adapter_id`, `policy_decision`
- `status`, `attempt`, `created_at`, `deadline`
- `approval_request_id` when a gated action is needed

Allowed lifecycle: `queued → planning → delegated → running → waiting_approval → completed | partial | failed | cancelled`.

State transitions must be persisted. Worker leases and heartbeats remain authoritative for execution ownership; expired leases may be recovered according to the existing queue retry policy.

## Security rules

- Never expose model, Telegram, MCP or agent credentials to the browser or commit them to Git.
- Enforce owner scope at every API, MCP tool, queue, memory, file and media boundary.
- Shell execution, code writes, deployments, destructive file operations and external messages require explicit approval and an isolated execution environment.
- Browser navigation must use the configured browser policy; reject arbitrary local-file and private-network access unless an explicitly trusted workflow requires it.
- Keep audit records for plan decisions, agent dispatch, tool calls, approvals, retries and outputs, with secrets and sensitive payloads redacted.
- Remote providers remain disabled unless the user explicitly consents for the relevant request.

## Incremental implementation gates

1. **Contract first:** define MausBot request, plan, agent capability, child-job and result schemas; add schema and lifecycle tests.
2. **Coordinator core — implemented foundation:** `src/mausbot/control.py` provides persistent owner-scoped agent/model registries, capability-based routing, local-first model selection, remote-data consent checks, approval-aware plans and injected-adapter execution. The authenticated workspace exposes catalog, registry, dry-run planning, local model chat and an approval-first task dispatch endpoint. Dispatch selects a configured agent, creates an owner-scoped task, and opens an exact task-bound human approval request whose server-side metadata binds the immutable MausBot plan ID to that task and agent. After approval, the task enqueue API validates that binding and propagates the plan ID into the queue payload; the dedicated worker atomically claims and completes/fails the same durable plan. SQLite plan persistence and atomic single-use execution claims are implemented through `SQLitePlanStore`: plan envelopes are owner-scoped, persisted across coordinator restarts, claimed atomically before adapter execution, and marked completed or failed. A crash after claim leaves the plan in `running` for operator recovery; the system intentionally does not replay potentially side-effecting work automatically. Bounded sequential dependency-aware workflows (up to 12 steps) are now implemented through `plan_workflow` and `execute_workflow`; the authenticated workspace API exposes dry-run planning and owner-scoped status, while trusted execution remains internal to injected coordinators. Parallel child-job fan-out and production workflow-worker integration remain future work. A standalone process entrypoint is available at `python -m src.jobs.worker_service`, with operator-selected factory loading and graceful SIGINT/SIGTERM shutdown.
3. **Hermes adapter:** pin a Hermes release, verify license and runtime requirements, launch it in a trusted worker, connect its MCP client to this project's MCP server, and run end-to-end tool contract tests.
4. **Telegram path — implemented integration:** `src.telegram.wsgi:application` validates the webhook secret and allowlist, then injects `MausBotTelegramHandler`. Private-chat commands route local chat, agent discovery, approval-first task creation, approve/reject/enqueue/status, and private image/audio/video analysis into the same owner-scoped stores. The production HTTPS host, actual bot credentials and executing the included webhook-registration CLI still require deployment.
5. **Specialists:** register one verified adapter at a time (vision, ASR, TTS, image generation, rendering, browser, coding and research); run health, authorization, timeout, retry and isolation tests before enabling it.
6. **Operations:** add structured logs, metrics, queue dashboards, backup/restore, process supervision, quotas and a recovery drill.
7. **Production gate:** deploy only after the chosen host passes persistence, networking, CPU/RAM/GPU, storage, process lifetime and security checks.

## Current status and honest boundary

Already present in the repository: Telegram webhook WSGI entrypoint, allowlisting, owner mapping, MausBot commands, multimodal media routing and a setWebhook/getWebhookInfo registration CLI; task and approval APIs; SQLite queue and worker framework; MCP task/memory/file/media/storyboard/voice tools; multimodal provider contracts and opt-in adapters; private media storage; storyboard/image/render orchestration contracts; dashboard foundations; MausBot's persistent agent/model registries, authenticated catalog/registration/planning API, local model chat endpoint, approval-first task dispatch endpoint, capability router and approval-aware coordinator; and an approval-gated OpenCode HTTP adapter/worker factory.

Still not live: production Telegram HTTPS hosting, target bot credentials and actual webhook registration, plus identity/session proxy, live OpenCode/Hermes/Aider model-task execution and trusted worker deployment, real OpenHands/OpenClaw/browser/research adapters, local inference servers/model weights, ComfyUI/FLUX deployment, MOSS-TTS service, production FFmpeg renderer, parallel child-job fan-out and production workflow-worker integration, and persistent production hosting.

**Do not mark an agent as operational until its adapter has passed a live end-to-end test on the target host.**
