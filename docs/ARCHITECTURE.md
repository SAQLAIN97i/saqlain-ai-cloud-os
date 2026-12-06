# Architecture Decision Record

**Status:** Draft — foundation research, not an implementation claim  
**Date:** 2026-12-06

## 1. Product goal

Saqlain AI Cloud OS is a Telegram-first control surface for a modular AI workspace. It should eventually support research, coding, browser, file and video tasks, with clear approvals for privileged actions.

## 2. Product controller and execution runtime

MausBot is the product-level coordinator and owns task intake, capability routing, agent selection, approvals and result aggregation. The control engine, owner-scoped registries and dry-run planning API are implemented. A local Hermes CLI adapter and an approval-gated OpenCode HTTP adapter are also implemented behind dedicated worker factories; neither runtime is installed or running by default.

## 3. Candidate foundation: Hermes Agent

The current leading candidate for the primary agent runtime is [NousResearch/Hermes Agent](https://github.com/NousResearch/hermes-agent).

The upstream project currently documents:
- A messaging gateway that includes Telegram.
- Built-in tools for terminal, files, web and browser workflows.
- Subagent delegation and Bot Mode.
- Persistent memory and skills.
- MCP connections to external tool servers.
- Multiple terminal execution backends, including local, Docker, SSH, Modal, Daytona and Vercel Sandbox.

These are upstream capabilities, not capabilities already installed or running in this project.

## 4. Integration strategy

Do not duplicate capabilities Hermes already provides. First test its native features. Add a separate specialist agent only when it provides a clearly missing capability.

Potential integration paths:
- **MCP:** preferred for exposing external tools to Hermes when the external project provides an MCP server.
- **ACP / API adapter:** use only after verifying the exact protocol and support on both sides.
- **Subprocess or container adapter:** only when the deployment runtime supports it safely.

No assumption is made that every third-party agent supports MCP, ACP or A2A natively.

## 5. Proposed logical layers

1. **Telegram interface** — user messages, commands and task notifications.
2. **Orchestrator** — Hermes Agent, subject to runtime and deployment validation.
3. **Specialist capabilities** — coding, research, browser, file and video tools; prefer native tools before adding separate agents.
4. **Workspace UI** — task status, approvals, logs and configuration.
5. **State layer** — persistent task records, memory and file references.
6. **Execution layer** — isolated terminal/browser/video execution with explicit resource and security limits.
7. **GPU inference worker** — a separate private, persistent compute host for large open-weight models. Telegram/serverless functions are control-plane/webhook components, not assumed to provide CUDA GPUs, persistent processes or large model storage.
8. **Multimodal models** — capability-specific local inference services: Qwen3-Omni for general audio/visual/video perception, Qwen3-ASR for Hindi speech transcription, Qwen3-VL for specialist image understanding, MOSS-TTS for multilingual speech generation, and ComfyUI with FLUX.1-schnell for storyboard image generation.

## 5. Multimodal compute requirement

Qwen3-Omni-30B-A3B-Instruct has published BF16 minimum GPU memory estimates of about 78.85 GB for 15-second video and 144.81 GB for 120-second video under the upstream Transformers setup. These estimates vary with runtime and are not guaranteed vLLM sizing. A 30B-A3B model is not a phone model just because only 3B parameters are active per token. Use a separate GPU worker and benchmark the exact model, quantization, video duration and serving runtime. The Android phone is a remote-control client. FLUX.1-schnell is a separate 12B image-generation model; run ComfyUI on the GPU worker and do not assume that the phone can host it.

## 6. Non-negotiable deployment gate

GitHub is source control, not a persistent compute host.

Telegram Serverless is a possible future target, but this project must not assume it can run Hermes or arbitrary Linux processes. Before selecting it, verify official limits for:
- supported languages and package installation
- execution duration and CPU/memory
- filesystem persistence
- outbound network access
- background processes and scheduled work
- webhook/HTTP requirements
- FFmpeg, browser and container availability

If a requirement is unsupported, record it as a blocker rather than silently switching to a VPS, Termux or another host.

## 7. Security

- Never commit Telegram bot tokens, API keys, OAuth tokens or passwords.
- Restrict who can control the bot; require pairing/allowlisting.
- Require approval for destructive file operations, shell commands, deployments and external messages.
- Isolate browser and terminal jobs where the runtime permits.
- Keep audit logs for tool calls and approvals.

## 8. Implementation sequence

1. Verify upstream Hermes capabilities and license.
2. Define runtime compatibility tests for the intended hosting target.
3. Create a minimal Telegram-to-orchestrator proof of concept.
4. Add task state and approval flow.
5. Add only the specialist adapters that pass compatibility tests.
6. Build the dashboard against stable task/status APIs.
7. Add video rendering after CPU, storage and execution limits are known.

## 9. Current implementation status

This repository contains tested architectural foundations and injectable adapters, not a deployed cloud service. The multimodal package now includes local OpenAI-compatible Qwen3-VL vision, Qwen3-Omni, Qwen3-ASR and MOSS-TTS adapters plus opt-in configuration. Hermes MCP exposes owner-scoped image/audio/video analysis, persistent multi-voice library and storyboard voice-assignment tools. No model weights or inference server are installed or connected. Hermes is not vendored, installed, configured or connected. No bot backend, production database, trusted browser worker, GPU worker or video renderer is running.
