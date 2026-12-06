# ADR-001: Hermes Agent as the planned orchestration runtime

- **Status:** Accepted for prototype evaluation; production adoption is conditional.
- **Date:** 2026-12-06
- **Decision owner:** Saqlain AI Cloud OS project

## Context

The project needs one central runtime to receive user requests, use tools, maintain conversations and delegate specialist work. Rebuilding all of those capabilities in this repository would duplicate a substantial agent platform.

The current repository contains a task metadata store, a small authenticated task HTTP API and a browser-only dashboard preview. It does not yet run an agent.

## Decision

Evaluate **Hermes Agent** as the primary agent runtime. Keep this repository as the product/workspace layer: dashboard, task and approval domain, configuration, and narrowly scoped integration adapters.

Do not fork or copy the Hermes runtime into this repository at this stage. Pin a reviewed upstream release or commit before any deployment integration.

## Evidence from upstream documentation

The upstream Hermes documentation describes:

- A gateway and messaging-platform adapters, including Telegram.
- An API server toolset intended for programmatic access.
- MCP clients that can connect to local stdio servers and remote HTTP MCP servers.
- Tool filtering that can restrict which external tools are exposed.
- A tool registry, terminal/file/browser tools, delegation facilities and multiple terminal environment backends.

References:
- Architecture overview: https://github.com/NousResearch/hermes-agent/blob/main/website/docs/developer-guide/architecture.md
- MCP integration: https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/mcp.md
- Toolset reference: https://hermes-agent.nousresearch.com/docs/reference/toolsets-reference
- MCP configuration reference: https://github.com/NousResearch/hermes-agent/blob/main/website/docs/reference/mcp-config-reference.md

These documents describe upstream capabilities; they do not prove that Hermes has been installed, configured or connected in this project.

## Proposed component boundaries

```text
Telegram user
    |
    v
Hermes Gateway / Telegram adapter
    |
    v
Hermes Agent runtime
    |                     |
    | MCP / API adapter   | approval-gated specialist delegation
    v                     v
Saqlain Workspace API    Coding / Research / Browser / Video tools
    |
    +--> Task metadata store
    +--> Approval records (future)
    +--> Dashboard (browser UI)
```

The diagram is a target design, not a deployed topology.

### Hermes responsibilities

- Conversation and agent loop.
- Tool discovery and invocation.
- Messaging gateway when Telegram is enabled through Hermes.
- Specialist delegation where supported by the selected Hermes configuration.
- Agent-side memory and session facilities, subject to explicit configuration.

### Saqlain workspace responsibilities

- Product dashboard and user-facing task views.
- Workspace task identifiers and lifecycle metadata.
- Approval policy and audit trail.
- A narrow integration surface for Hermes to read/create/update workspace tasks.
- User identity mapping and workspace-specific authorization.

### Specialist tools

Specialists should be exposed as explicit, least-privilege tools or separately supervised services. A tool integration is not automatically an independent agent. Do not label a card as connected until a real health check succeeds.

## Integration approach

1. First evaluate a pinned Hermes release in a disposable test environment.
2. Prefer Hermes' documented MCP integration for exposing workspace operations as tools.
3. Keep the current REST task API as the dashboard/backend boundary; add an MCP adapter only after its authentication and identity model are designed.
4. Expose a minimal allowlist of workspace tools. Do not expose unrestricted filesystem or shell access to the model by default.
5. Require explicit approval for destructive actions, external publishing, spending, credential changes and other consequential operations.
6. Keep secrets in the runtime's secret store/environment, never in this Git repository or browser JavaScript.
7. Preserve an adapter boundary so another runtime can replace Hermes without rewriting the dashboard or task store.

## Telegram decision

Hermes documents a Telegram gateway adapter. Prefer testing that native integration before maintaining a separate custom Telegram command runtime. The current custom webhook code remains a minimal prototype and is not yet wired to a deployed endpoint.

Telegram Serverless remains a separate deployment possibility. Do not assume it can run Hermes, Python dependencies, subprocesses, browsers or persistent storage until its actual runtime contract and access are verified.

## Risks and open questions

- Hermes runtime dependencies and resource requirements may not fit the eventual hosting target.
- Terminal, browser and file tools create a large security boundary; enable only what is needed.
- Hermes session memory and workspace task data are different concerns and must not be conflated.
- MCP transport, authentication and user identity propagation need an explicit design.
- The selected upstream repository/release must be verified for license, maintenance, security advisories and Android/target-host compatibility before deployment.
- This project has no agent execution environment today.

## Acceptance criteria for a real integration

- A pinned upstream version and installation record exist.
- A health check proves the Hermes runtime is online.
- A test conversation can invoke one harmless workspace task tool.
- Unauthorized users cannot access workspace tasks.
- Tool allowlists and approval gates are tested.
- Secrets are not present in Git history or client-side assets.
- Telegram and dashboard requests map to the correct user/workspace identity.

## Consequences

This decision avoids rebuilding an agent runtime, while keeping Saqlain-specific task management and UI independent. It does not mean Hermes is already installed or that any AI agent is currently connected.
