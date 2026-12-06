# Multimodal Perception Engine

## Goal

Provide one owner-scoped interface for understanding images, audio and uploaded video while keeping model providers interchangeable. The application does not assume one model is best at every modality.

## Model selection policy

- Prefer genuinely open-source releases where the complete source and relevant training components are available; otherwise label the model accurately as **open-weight**.
- Prefer permissive, clearly documented licenses (Apache-2.0 or MIT) when capability and quality are comparable. Review model, tokenizer, processor, dataset and runtime licenses separately before production use.
- Select models by measured task quality, latency, memory/VRAM, language coverage, serving compatibility and total cost—not parameter count or marketing claims alone.
- Maintain a capability-specific shortlist: general reasoning/tool use, image/document understanding, video understanding/grounding, speech recognition, audio event understanding, and natural speech generation.
- Recheck official model cards, release dates, licenses and supported serving runtimes before pinning a model. Keep provider adapters and model IDs configurable; never bake a paid API or a single vendor into the core.
- Initial evaluation shortlist (not yet installed or connected):
  - **Unified vision + audio + video + speech output:** Qwen3-Omni-30B-A3B-Instruct is the first integrated-model candidate. Its upstream project documents image, audio, video and text input with text and speech output; its open weights are Apache-2.0. It lists 19 speech-input and 10 speech-output languages; neither list includes Hindi, so pair it with Qwen3-ASR for Hindi transcription and MOSS-TTS for Hindi speech generation. For analysis-only deployments, the Thinking checkpoint can avoid loading the speech-generation stages.
  - **Image/document understanding:** Qwen3-VL-8B-Instruct is the generic vision adapter default. Its model card is Apache-2.0 and upstream documents a vLLM OpenAI-compatible serving path. Benchmark OCR, charts, screenshots and document QA against the omni model.
  - **Video grounding, pointing and tracking:** Ai2 Molmo2-8B is a specialist candidate with image/video grounding and tracking. Its model card lists Apache-2.0 weights, but the model card also notes third-party dataset terms that may be academic/non-commercial only. Review dataset and Responsible Use terms before any commercial use; keep it an optional specialist, not the default.
  - **Hindi speech recognition:** Qwen3-ASR 0.6B/1.7B explicitly lists Hindi among 30 languages plus 22 Chinese dialects and is Apache-2.0. The 0.6B model is the initial efficiency candidate; compare 1.7B accuracy on noisy Indian-accented speech.
  - **Hindi natural speech generation:** MOSS-TTS-Local-Transformer-v1.5 is the initial choice: a 4B model with 48 kHz stereo output, Hindi among 31 languages, zero-shot voice cloning and Apache-2.0 project licensing. It has a documented OpenAI-compatible `/v1/audio/speech` endpoint on SGLang-Omni. Evaluate Hindi pronunciation, prosody, speaker similarity and long-form stability with native-speaker listening tests. The larger 8B MOSS-TTS-v1.5 remains a quality comparison candidate.
  - **Local image generation:** ComfyUI is the separate GPL-3.0-licensed workflow server; FLUX.1-schnell weights are Apache-2.0 and support 1–4-step distilled generation. The application uses ComfyUI's documented local `/prompt`, `/history/{prompt_id}` and `/view` routes. Model files and ComfyUI remain host-installed; the application adapter does not bundle either.
  - **Additional small omni candidate:** MiniCPM-o 2.6 is documented as an 8B end-to-end image/video/audio model, but upstream documentation lists approximately 8 GB RAM for its CPU GGUF and substantially more GPU memory for other variants. Keep it as a comparison candidate, not a claim that a newer 4.5 release is verified.
  - Verify the exact model-card license, tokenizer/processor terms, datasets, code dependencies and serving support before pinning weights. Open-weight is not automatically equivalent to fully open-source.
- Official references: [Qwen3-Omni](https://github.com/QwenLM/Qwen3-Omni), [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL), [Molmo2](https://github.com/allenai/molmo2), [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR), [MOSS-TTS](https://github.com/OpenMOSS/MOSS-TTS), and [MiniCPM-o](https://github.com/wittech/MiniCPM-o).

## Compute reality

Qwen3-Omni is a large cloud-worker model, not an Android-phone model. The upstream BF16 Transformers memory table reports approximately 78.85 GB minimum for a 15-second video and 144.81 GB for a 120-second video for the Instruct checkpoint; the Thinking checkpoint is lower but still requires substantial GPU memory. These are model-specific theoretical figures, not universal vLLM sizing guarantees. The deployment must benchmark the exact vLLM-Omni version, GPU topology, quantization and clip lengths before accepting jobs. The Android device remains a Telegram/dashboard remote control; inference runs on a separate GPU host.

A documented local server launch is:

`vllm serve Qwen/Qwen3-Omni-30B-A3B-Instruct --omni --host 127.0.0.1 --port 8091`

The Qwen3-Omni vLLM-Omni example uses the OpenAI-compatible Chat Completions endpoint and `video_url`; its UI example sets `mm_processor_kwargs.use_audio_in_video=true` to include the video's audio track. The adapter follows that request shape.

For image/document understanding:

`vllm serve Qwen/Qwen3-VL-8B-Instruct --host 127.0.0.1 --port 8000`

For Hindi speech transcription:

`sglang serve --model-path Qwen/Qwen3-ASR-1.7B --served-model-name Qwen/Qwen3-ASR-1.7B --trust-remote-code --host 127.0.0.1 --port 8001`

The ASR adapter posts multipart audio to `/v1/audio/transcriptions`, which the Qwen3-ASR vLLM/SGLang serving paths document as an OpenAI-compatible endpoint.

Keep every server bound to loopback behind the private worker process; do not expose inference endpoints publicly. These commands require a compatible CUDA/GPU host and do not run on the Android phone.

For Hindi TTS, the documented SGLang-Omni launch is:

`sgl-omni serve --model-path OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5 --host 127.0.0.1 --port 8002`

The TTS adapter sends to `http://127.0.0.1:8002/v1/audio/speech`. The example ports are intentionally distinct: Qwen3-VL on 8000, Qwen3-ASR on 8001, MOSS-TTS on 8002, and Qwen3-Omni on 8091. The model accepts an optional language hint and reference audio/transcript for voice cloning; reference audio is read from the user's private asset store and sent only to this local endpoint.

## Implemented in this milestone

- Typed capability/request/result contracts.
- Capability-aware provider routing and local-first data policy.
- Remote providers are excluded unless the caller explicitly sets `allow_remote=True`.
- Image understanding and speech-to-text orchestration over existing private, owner-scoped media assets. Transcription-only requests can use a specialist ASR provider without falsely requiring audio-event understanding.
- Uploaded-video orchestration using native Qwen3-Omni video input (including the documented embedded-audio option) or an injected trusted decoder that returns timestamped frames and optional audio.
- Bounded frame count, frame size, audio size and video duration validation.
- Local OpenAI-compatible vision and ASR HTTP adapters with loopback-only endpoint validation, bounded timeouts/responses and no default hosted-service access.
- Local Qwen3-Omni adapter for mixed image/audio/video requests through the documented vLLM-Omni Chat Completions format; native video input can request embedded-audio processing and bypass a separate FFmpeg decoder.
- Local MOSS-TTS-Local-Transformer-v1.5 adapter for Hindi-capable WAV generation, optional style/language hints and owner-scoped reference-audio voice cloning; WAV headers and duration are validated.
- MOSS-TTS renderer adapter matches the existing FFmpeg storyboard narration interface, passes each scene's language and delivery style, and resolves persistent owner-scoped voice profiles that reference private audio assets and transcripts; non-default speech speed is applied by FFmpeg atempo filters from 0.25× to 4×.
- Local ComfyUI image generation adapter submits a deployment-owned API workflow to a loopback-only server, polls execution history, downloads only validated output images, and stores them as private owner-scoped assets.
- Storyboard image generation is queued through SQLite and atomically attaches the generated image to the requested scene; worker heartbeats, per-job owner context and image/file size limits are enforced.
- Hermes MCP can create, list and delete voice profiles and update storyboards to assign profile IDs per scene.
- Environment-based provider factory with all model integrations disabled by default; it only permits loopback HTTP endpoints and can enable Omni, ASR, specialist vision, MOSS-TTS and ComfyUI independently. A shared renderer factory wires FFmpeg, MOSS-TTS and the persistent owner-scoped voice library.
- Dedicated Hindi-capable Qwen3-ASR route is kept separate from Qwen3-Omni because the latter's published speech-input list does not include Hindi.
- Fake-adapter tests; no model weights, provider SDK, decoder or remote endpoint is bundled.

## Workspace analysis API

The authenticated workspace API exposes `POST /media/assets/{asset_id}/analyze`. It resolves the asset through the authenticated actor's private MediaAssetStore and dispatches by MIME type:

- Images use the configured local vision provider.
- Audio defaults to speech transcription; send `{"mode":"understand"}` for audio-event understanding.
- Videos use native Qwen3-Omni video input by default. When the optional file-based FFmpeg sampler is enabled, the service materializes the owner-checked source to a private temporary file and samples timestamped frames plus a short audio excerpt without loading the original video into RAM.
- An optional `prompt` lets the user ask a targeted question. The response includes provider/model IDs, analysis text, optional transcript and warnings.

The dashboard Media Library exposes Analyze controls for uploaded assets. The persistent workspace API factory injects the local provider router from environment configuration. All providers remain disabled by default; the endpoint returns 503 until a compatible local model is explicitly enabled and running. No hosted provider is enabled automatically.

## Video sampling boundary

The optional `FFmpegVideoExtractor` is enabled only with
`SAQLAIN_VIDEO_EXTRACTOR_ENABLED=1` on a trusted host with FFmpeg and FFprobe
installed. It uses argument arrays (never a shell), a bounded subprocess
timeout, private temporary files and configurable sampling controls:

- Up to 12 evenly spaced JPEG keyframes by default (configurable up to 31 to fit the Omni adapter's 32-part limit including audio), scaled to 640 pixels wide
  and bounded to 1 MB each.
- A total extracted-media budget of 12 MB by default (configurable up to 14 MB)
  to stay below the local Omni request-body ceiling after base64 encoding.
- A mono 16 kHz WAV excerpt from the first 30 seconds by default, reduced or
  omitted if the remaining media budget cannot accommodate it.
- The result includes warnings when audio is absent or only a partial audio
  excerpt was sampled.
- Source videos up to four hours are accepted by the extractor; actual model
  context/request limits still apply.

The original upload is copied from owner-scoped storage to a generated
temporary filename in 1 MiB chunks and verified by size and SHA-256 before
FFmpeg sees it. The source video is never loaded fully into RAM. Extracted
frames/audio are then sent to the configured model, so this is bounded-memory
preprocessing, not streaming model inference or full-length audio
transcription. The default native Qwen3-Omni path remains available without
FFmpeg and is subject to the model server's native-video request limit.

No model weights, ComfyUI server, inference server, ASR/TTS runtime, FFmpeg
binary, live camera or microphone service is bundled or deployed by this
package. A provider must declare every capability it actually supports. An
absent provider fails closed with an actionable error; the code does not
return pretend analysis.

## Security and privacy

- Callers provide only opaque asset IDs; bytes are fetched through `MediaAssetStore` with owner checks and integrity verification.
- No arbitrary URLs, filesystem paths or shell commands enter the perception API.
- Remote media transmission requires explicit consent at the call boundary.
- Any future remote adapters must implement TLS, bounded timeouts, response-size limits, secret redaction, retry policy and provider-side retention review. The current local adapters require loopback-only endpoints, disable redirects and bypass environment proxies.
- The production video extractor uses a host-configured executable/runtime, argument arrays, a local-file/pipe protocol allowlist, isolated temporary storage and a bounded media budget. Run FFmpeg in a sandbox/container with only the temporary input/output directories mounted and network disabled; the file protocol can still access local paths visible to the process. Do not execute user-supplied FFmpeg arguments.

## Next integration gates

1. Benchmark shortlisted open models on image QA/OCR, long-video event questions, speech transcription (including Indian English/Hindi), audio event recognition and multilingual TTS.
2. Confirm exact model/runtime license and hardware needs.
3. Deploy a compatible vLLM-Omni build with Qwen3-Omni-30B-A3B-Instruct and run live image/audio/video adapter contract tests.
4. Deploy Qwen3-ASR separately for Hindi transcription and verify accuracy on Indian-accented/noisy speech.
5. Deploy SGLang-Omni with MOSS-TTS-Local-Transformer-v1.5 and run live Hindi TTS and voice-cloning tests against the existing persistent Voice Library.
6. Deploy ComfyUI with a reviewed FLUX.1-schnell API workflow; benchmark scene consistency, prompt adherence, output size and latency on the selected GPU host.
7. Benchmark the opt-in file-based sampler on real long videos; extend sampled audio into timestamped ASR chunks for full-length transcripts and measure frame/audio coverage against model context limits.


## Image generation upstream references

- [ComfyUI server routes and HTTP/WebSocket API](https://github.com/Comfy-Org/docs/blob/main/development/comfyui-server/comms_routes.mdx)
- [ComfyUI source repository and GPL-3.0 license](https://github.com/Comfy-Org/ComfyUI)
- [Black Forest Labs FLUX.1-schnell model card and Apache-2.0 weights](https://huggingface.co/black-forest-labs/FLUX.1-schnell)
