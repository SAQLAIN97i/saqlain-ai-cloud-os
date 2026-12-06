# Multimodal Perception Engine

## Goal

Provide one owner-scoped interface for understanding images, audio and uploaded video while keeping model providers interchangeable. The application does not assume one model is best at every modality.

## Model selection policy

- Prefer genuinely open-source releases where the complete source and relevant training components are available; otherwise label the model accurately as **open-weight**.
- Prefer permissive, clearly documented licenses (Apache-2.0 or MIT) when capability and quality are comparable. Review model, tokenizer, processor, dataset and runtime licenses separately before production use.
- Select models by measured task quality, latency, memory/VRAM, language coverage, serving compatibility and total cost—not parameter count or marketing claims alone.
- Maintain a capability-specific shortlist: general reasoning/tool use, image/document understanding, video understanding/grounding, speech recognition, audio event understanding, and natural speech generation.
- Recheck official model cards, release dates, licenses and supported serving runtimes before pinning a model. Keep provider adapters and model IDs configurable; never bake a paid API or a single vendor into the core.
- Evaluate current open candidates such as Qwen multimodal/Omni families, Gemma multimodal releases, MiniCPM-V/o, Molmo, and specialist ASR/TTS models against a fixed internal test set. These are evaluation candidates, not connected providers or an assertion that every family has the same license or capabilities.

## Implemented in this milestone

- Typed capability/request/result contracts.
- Capability-aware provider routing and local-first data policy.
- Remote providers are excluded unless the caller explicitly sets `allow_remote=True`.
- Image understanding and audio understanding/transcription orchestration over existing private, owner-scoped media assets.
- Uploaded-video orchestration using an injected trusted decoder that returns timestamped frames and optional audio.
- Bounded frame count, frame size, audio size and video duration validation.
- Fake-adapter tests; no model weights, provider SDK, decoder or remote endpoint is bundled.

## Not yet connected

No actual model provider, ASR model, TTS model, FFmpeg decoder, streaming input, live camera or microphone service is enabled by this package. The host must inject a reviewed provider adapter and trusted video extractor. A provider must declare every capability it actually supports. An absent provider fails closed with an actionable error; the code does not return pretend analysis.

## Security and privacy

- Callers provide only opaque asset IDs; bytes are fetched through `MediaAssetStore` with owner checks and integrity verification.
- No arbitrary URLs, filesystem paths or shell commands enter the perception API.
- Remote media transmission requires explicit consent at the call boundary.
- Production adapters must implement TLS, bounded timeouts, response-size limits, secret redaction, retry policy and provider-side retention review.
- The production video extractor must use a host-configured executable/runtime with argument arrays, isolated temporary storage, resource quotas and network disabled. Do not execute user-supplied FFmpeg arguments.

## Next integration gates

1. Benchmark shortlisted open models on image QA/OCR, long-video event questions, speech transcription (including Indian English/Hindi), audio event recognition and multilingual TTS.
2. Confirm exact model/runtime license and hardware needs.
3. Add one real adapter per capability family and contract tests against local inference endpoints.
4. Add trusted FFmpeg extraction and verify malformed media handling/resource limits.
5. Only then expose perception tools to Hermes and the Telegram/dashboard interfaces.
