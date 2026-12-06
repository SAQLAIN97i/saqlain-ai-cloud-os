# Runtime Compatibility Test Plan

**Status:** Not tested  
**Purpose:** Decide whether Telegram Serverless can host the required runtime without assuming unsupported capabilities.

This is a test checklist, not a claim that Telegram Serverless supports these features.

## Required capabilities

| Capability | Why the project needs it | Status | Evidence / notes |
|---|---|---|---|
| HTTPS webhook or supported bot update delivery | Receive Telegram updates | Not tested | Verify official platform documentation |
| Python runtime and version control | Hermes runtime compatibility | Not tested | Check supported language/runtime |
| Install Python dependencies | Install agent packages | Not tested | Check package installation rules |
| Persistent writable storage | Preserve config, sessions and task state | Not tested | Determine persistence and quotas |
| Long-running process support | Keep an agent gateway alive | Not tested | Check execution lifetime and background process rules |
| Outbound HTTPS networking | Reach model providers and APIs | Not tested | Check egress restrictions |
| Environment secrets | Store bot and provider credentials safely | Not tested | Must not store secrets in source code |
| CPU and memory limits | Estimate agent workload capacity | Not tested | Obtain documented quotas |
| Shell/subprocess support | Agent tool execution | Not tested | Check process restrictions |
| Browser automation support | Run browser tasks | Not tested | Check Chromium/browser availability |
| FFmpeg support | Render video workflows | Not tested | Check binary availability and execution limits |
| Scheduled/background jobs | Continue or resume tasks | Not tested | Check scheduler and lifecycle behavior |

## Pass criteria

A capability passes only when official documentation or a reproducible test confirms it. Marketing descriptions or assumptions are insufficient.

## Decision rules

- **Pass:** implement a small proof of concept for that capability.
- **Partial:** design a reduced feature and document the limitation.
- **Fail / unavailable:** mark the feature blocked for this deployment target.
- Do not silently move execution to a VPS, Termux, Codespaces or another host. Any change to the user's hosting constraint requires explicit agreement.

## First proof of concept

Once the platform's documented limits are available, test only the smallest safe path:

1. Receive a Telegram update.
2. Validate the sender against an allowlist.
3. Return a static acknowledgement.
4. Confirm logs and secret handling.
5. Confirm the process lifecycle and persistence behavior.

Do not connect a powerful shell, browser or video renderer until authentication, isolation and approval controls are in place.
