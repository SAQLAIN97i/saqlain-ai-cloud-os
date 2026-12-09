# Upstream open-source integration policy

**Status:** ECC 2.2.0 is pinned and installed by the agent worker; other third-party runtimes remain subject to individual review.  
**Reviewed:** 2026-12-06

Reuse mature projects where they improve reliability, speed, or capability. Inspect exact releases, licenses, dependency trees, security models and runtime requirements before adding dependencies. Pin versions and retain adapter boundaries.

## Candidates

| Project | GitHub-reported license | Intended role | Decision |
|---|---|---|---|
| [Playwright](https://github.com/microsoft/playwright) | Apache-2.0 | Deterministic browser runtime and tests | Preferred candidate; requires network isolation and SSRF-safe routing |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | Optional model-driven browser planning | Evaluate after Playwright; local/self-hosted mode only by default |
| [uv](https://github.com/astral-sh/uv) | Apache-2.0 | Fast, reproducible Python environments | Adopt after lockfile and Python compatibility check |
| [HyperFrames](https://github.com/heygen-com/hyperframes) | Apache-2.0 | HTML scene composition and video rendering | Evaluate as optional renderer; retain FFmpeg |
| [Promptfoo](https://github.com/promptfoo/promptfoo) | MIT | Prompt/agent regression evaluation | Add when stable fixtures exist |
| [LiteLLM](https://github.com/BerriAI/litellm) | NOASSERTION at repository level | Provider gateway, retries and fallback | Defer until Hermes/provider routing ownership and component licenses are clear |
| [Langfuse](https://github.com/langfuse/langfuse) | NOASSERTION at repository level | Tracing and evaluation | Defer; self-hosting adds database/service operations |
| [Remotion](https://github.com/remotion-dev/remotion) | NOASSERTION at repository level | React video composition | Defer pending current license and commercial-use review |
| [FFmpeg](https://github.com/FFmpeg/FFmpeg) | Varies by build configuration | Encoding and muxing | Use documented host build; comply with exact build license |

Popularity/activity are discovery signals, not proof of security or production readiness. Star counts change and are not quality guarantees.

## Integration rules

1. Preserve task, approval, ownership, queue and renderer contracts.
2. Browser automation stays behind BrowserController; re-check redirects and enforce network-level egress controls. Application URL validation alone is not a complete SSRF defense.
3. No mandatory vendor cloud for an open-source library; hosted services remain optional and disabled by default.
4. Keep renderers injectable. Never pass untrusted HTML, JavaScript, shell commands or caller-provided executable paths across trusted boundaries.
5. Use bounded concurrency, queue heartbeats, private streaming storage and cancellation/recovery. Unlimited project duration does not mean unlimited concurrent jobs or infrastructure resources.
6. Require tests for failures, lease loss, cancellation, ownership and resource use, plus a real smoke test on the target worker.
7. Do not copy upstream source files; add documented dependencies/adapters and retain required notices.

## Staged order

1. Unlimited application-level render duration with optional per-job cap.
2. Playwright runtime after redirect, DNS-rebinding and private-network defenses are enforced at the worker/network boundary.
3. uv lockfile and reproducible CI.
4. HyperFrames benchmarked against FFmpeg for quality, speed, memory and output size.
5. Promptfoo regression tests; evaluate telemetry separately.\n6. Keep ECC upgrades explicit via `MAUSBOT_ECC_REF`; validate adapter changes before changing the pin.
