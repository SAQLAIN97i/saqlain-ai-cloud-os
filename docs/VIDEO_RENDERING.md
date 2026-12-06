# Video rendering boundary

The repository defines a bounded render contract and queue integration, not a
deployed rendering service. `src/video/rendering.py` validates render budgets;
`src/video/render_queue.py` creates owner-scoped SQLite jobs and provides an
injectable queue adapter; `src/video/outputs.py` stores completed MP4/WebM
outputs privately with owner checks and SHA-256 integrity verification.

## Queue contract

A render job uses the reserved agent ID `video-renderer`. Its payload contains
only an opaque project ID, validated render budget and owner ID copied from
trusted server context. The worker host injects `QueuedVideoRenderAdapter` under that reserved ID. The trusted injected adapter is the readiness gate for this reserved built-in workflow; it does not require a synthetic per-user agent-registry row. The worker injects a reserved owner context from the authoritative SQLite job row; the adapter rejects any mismatch with the queued payload. It then re-fetches the project under that owner, reads referenced media through the owner-checked `MediaAssetStore`, and writes verified output to `RenderOutputStore`.

## Resource limits

Defaults are 720×1280 and 24 fps. Width and height are limited to 1920 pixels
per dimension and frame rate to 30 fps; width and height must be even.
**Project duration is unlimited by default.** A caller may optionally provide
max_duration_seconds as a positive integer to impose a per-job duration cap;
there is no built-in 900-second or 1,800-second ceiling. There is **no
application-level output byte ceiling** and **no wall-clock timeout for
rendering**: output size and practical duration are constrained by available
storage, CPU/RAM, worker availability, and any limits imposed by the
host/platform. A render may run as long as needed, and may produce a file
larger than 250 MB. The renderer must continue calling the heartbeat callback
so the worker can renew its queue lease. Unlimited application duration does
not override infrastructure timeouts, storage quotas, or operational safety
controls.

## Runtime and deployment boundary

The repository includes a concrete opt-in FFmpeg storyboard renderer and queue adapter. A trusted host must install FFmpeg with libx264 and AAC support, persist private stores, configure a worker factory and inject the renderer. The code does not install FFmpeg, launch a renderer, expose a public render service or provide a cloud runtime. CI uses fake executables and does not validate real video output.

## Authenticated output downloads

The WSGI workspace API can expose completed outputs when constructed with a
private `RenderOutputStore` as `render_output_store`. An authenticated
`GET /video/outputs/{output_id}/download` streams MP4/WebM in 256 KiB chunks
with a content length and attachment filename. The actor comes only from the
API bearer-token authenticator; output IDs are opaque and requests for another
owner's output return the same 404 response as a missing output.

Before sending response headers, the store verifies file size and SHA-256 in
bounded 256 KiB reads, then rewinds the file for streaming. This avoids holding
the entire video in memory and detects corrupted stored files before the
download begins, at the cost of reading the file once for verification and
again for delivery. The response is private/no-store and sets
`X-Content-Type-Options: nosniff`. The storage directory must remain private;
do not expose it through static hosting or a public file server.

This is an implemented API capability, not a deployed download service. A
secure authenticated WSGI deployment and persistent private storage are still
required.

## FFmpeg renderer integration

`src/video/ffmpeg_renderer.py` now contains an opt-in `FFmpegRenderer`.
It invokes a discovered FFmpeg executable with an argument array (never a
shell command), stages referenced image assets in a temporary directory, and
builds an MP4 slideshow from storyboard scenes. Scenes without an image use
simple alternating background cards. Narration can be synthesized through an injected Voicebox-compatible or MOSS-TTS adapter, muxed per scene, and allowed to extend the scene rather than truncating speech. For adapters that do not implement speed controls, FFmpeg atempo filters support 0.25×–4× playback speed. Visual prompts do not yet generate images. Each scene currently uses its first referenced asset.

The renderer polls the process and renews the queue lease through the supplied
heartbeat callback. If the lease is lost, it terminates FFmpeg. It writes the
finished video to a temporary file rather than returning the entire MP4 as a
Python bytes object. `QueuedVideoRenderAdapter` recognizes that file result
and copies it into private output storage in 1 MiB chunks, calculating its
SHA-256 digest as it writes.

A worker host can inject it as follows:

```python
from src.video.ffmpeg_renderer import FFmpegRenderer
from src.video.render_queue import QueuedVideoRenderAdapter

adapter = QueuedVideoRenderAdapter(projects, assets, outputs, FFmpegRenderer())
adapters = {"video-renderer": adapter}
```

FFmpeg must be installed on the worker host with the `libx264` encoder
available. CI uses a small fake executable to test process orchestration; it
does not render or validate a real video. The renderer is not automatically
installed, launched, or deployed by GitHub, and host storage/runtime limits
still apply. Image and audio generation remain separate integrations.

## Voicebox TTS API adapter

`src/video/voicebox_tts.py` provides an optional client for Voicebox's
OpenAI-compatible `POST /v1/audio/speech` endpoint. It accepts a configured
base URL, model and Voicebox voice-profile name, sends narration text as JSON,
and validates that the response is a readable WAV before returning its audio
bytes and measured duration. The default endpoint is
`http://127.0.0.1:17493`, matching Voicebox's documented local API.

Example:

```python
from src.video.voicebox_tts import VoiceboxTTS

tts = VoiceboxTTS(
    base_url="http://127.0.0.1:17493",
    model="tts-1",
    voice="Morgan",  # use a profile name configured in Voicebox
)
audio = tts.synthesize("Welcome to the story.")
```

This is a client adapter and connectivity/test foundation; it does not install
or launch Voicebox, download voice models, or make a local desktop service
reachable from a remote worker. Keep the Voicebox API bound to a trusted
interface; do not expose it publicly without authentication and network
controls. Actual audio muxing and automatic duration extension are implemented; a live speech server and deployment remain required. Voice/model availability and
licensing depend on the selected Voicebox engine and model weights.

## Narration synchronized rendering

The FFmpeg renderer accepts an optional Voicebox-compatible or MOSS-TTS speech synthesizer.
When configured, it generates one WAV narration clip per narrated scene,
inserts silence for scenes without narration, and muxes synchronized audio and
video. Scenes extend automatically to fit the full spoken clip rather than
trimming speech. The combined duration is checked against the render budget.
A project containing narration fails clearly if no synthesizer is injected.

Example worker construction:

    from src.video.voicebox_tts import VoiceboxTTS
    from src.video.ffmpeg_renderer import FFmpegRenderer
    from src.video.render_queue import QueuedVideoRenderAdapter

    tts = VoiceboxTTS(
        base_url="http://127.0.0.1:17493",
        model="tts-1",
        voice="Morgan",
    )
    renderer = FFmpegRenderer(speech_synthesizer=tts)
    adapter = QueuedVideoRenderAdapter(projects, assets, outputs, renderer)

The selected speech server must be running and reachable by the worker; this repository does not install or launch it. The worker also needs FFmpeg with libx264 and AAC support.
CI uses fake executables and synthetic WAV data, so it validates orchestration
and synchronization logic, not perceptual output quality.

## Per-scene narration controls

Each storyboard scene may optionally define:

- `voice_profile`: Voicebox profile name; overrides the client's default voice.
- `speech_speed`: numeric playback rate from 0.25 to 4.0; defaults to 1.0.
- `language`: BCP-47-style language tag such as `hi-IN` or `en-US`.
- `delivery_style`: short descriptive label for the intended performance.

The renderer passes the selected profile and speed to the Voicebox-compatible
speech client for that scene. Language and delivery style are retained as
validated project metadata to help select a matching Voicebox profile/engine;
the generic OpenAI-compatible request used here does not currently translate
those two metadata fields into engine-specific controls. For language and
expressive delivery, choose a Voicebox profile/model that supports the target
language and style. Model-specific instructions and paralinguistic tags need
a future engine-aware adapter rather than being guessed by this generic client.

Example scene:

    {
        "narration": "Namaste! Aaj ki kahani shuru hoti hai.",
        "voice_profile": "Asha",
        "language": "hi-IN",
        "speech_speed": 1.1,
        "delivery_style": "Warm, cheerful storyteller"
    }

## Voicebox voice discovery

The Voicebox adapter can query the local service's documented profile endpoints:

- `GET /profiles` lists saved profiles and returns stable profile IDs plus names and metadata.
- `GET /profiles/presets/{engine}` lists built-in preset voices for supported engines (the current upstream route explicitly implements Kokoro and Qwen Custom Voice presets).

Use `VoiceboxTTS.list_profiles()` and `VoiceboxTTS.list_preset_voices("kokoro")` to populate a future voice selector. Saved profiles expose their profile ID separately from the display name; preset voices expose their engine-specific voice ID. The adapter returns `selection_value` as a convenience, but callers must use the selection format expected by the chosen synthesis route. The existing OpenAI-compatible `/v1/audio/speech` integration has not yet been proven to accept every profile ID or preset ID, so discovery must not be treated as proof of synthesis compatibility. The API is queried only when the configured Voicebox host is reachable. No profile list is bundled or hard-coded.

## Dashboard voice library

The authenticated workspace API exposes read-only voice discovery routes when
constructed with a configured `VoiceboxTTS` client:

- `GET /video/voices/profiles` returns saved Voicebox profiles.
- `GET /video/voices/presets/{engine}` returns preset voices for an engine.

The web workspace includes a Voice Library panel that calls these same-origin
routes, displays saved profiles and preset voices, and shows the selected
voice's metadata. The API returns `503 voicebox_unavailable` until the trusted
backend injects a Voicebox client. A deployment can configure it with
`VoiceboxTTS(base_url=...)` and pass it as `voicebox_client` to
`create_app(...)`. Keep the Voicebox service on a trusted network; do not
expose its local API directly to an untrusted browser. The current panel is a
voice browser/selector preview, not yet a storyboard editor and it does not
persist a selected voice to a scene.

## Authenticated storyboard API and editor

`VideoProjectStore` now supports validated, owner-scoped storyboard updates.
The workspace API exposes:

- `GET /video/projects` — list the authenticated actor's projects.
- `POST /video/projects` — create a project with one or more scenes.
- `GET /video/projects/{project_id}` — retrieve an owned project.
- `PUT /video/projects/{project_id}` — replace project metadata and scenes after full validation.

The dashboard's Storyboard Studio can create projects, add scenes, switch
between scenes, load saved projects, and assign the selected Voicebox profile
to an individual scene. It saves the complete scene list through the
authenticated API, preserving each scene's narration, visual prompt, duration,
voice profile, language, speed, delivery style and asset references. Scene
updates are owner-scoped; another actor receives the same 404 response as a
missing project.

To enable this capability, construct the API with a persistent
`VideoProjectStore` and the Voicebox client, for example:

```python
from src.video.projects import VideoProjectStore
from src.video.voicebox_tts import VoiceboxTTS

app = create_app(
    task_store,
    api_token,
    video_project_store=VideoProjectStore("/private/data/video-projects.json"),
    voicebox_client=VoiceboxTTS(base_url="http://127.0.0.1:17493"),
)
```

The browser editor requires the secure same-origin authenticated session/proxy
already required by the workspace API. This is storyboard persistence, not a
deployed application or a live Voicebox connection.

## Authenticated render enqueue

The workspace API also accepts `POST /video/projects/{project_id}/render`.
It checks project ownership, requires the actor's `video-renderer` registry
entry to be `configured` or `online`, validates the bounded render budget,
and enqueues through the existing SQLite queue. The dashboard saves the current
storyboard before requesting a draft 720×1280, 24 fps job. The response exposes
only job ID, state, agent ID and creation time; the private job payload is not
returned.

A queued job is not a rendered video. The host still needs a running worker
with `QueuedVideoRenderAdapter`, a trusted FFmpeg renderer, private asset and
output stores, FFmpeg codecs, and periodic lease heartbeats. If the renderer
agent is not configured, the API returns `409 video_renderer_not_ready`
instead of accepting work that cannot be processed.

## Render job status and export downloads

The authenticated API provides `GET /jobs/{job_id}` with owner-scoped,
redacted job metadata and `GET /video/outputs` with the current actor's
completed export metadata. Neither endpoint exposes queue payloads or another
actor's files. The dashboard polls a queued render job, reports completion or
failure, then lists the matching project's exports with authenticated
download links. Downloads continue through the existing integrity-checked
`GET /video/outputs/{output_id}/download` endpoint.


## MOSS-TTS and persistent Voice Library

The local MOSS-TTS adapter uses the SGLang-Omni OpenAI-compatible /v1/audio/speech endpoint. It supports Hindi language hints, style instructions, and reference-audio voice cloning from the persistent owner-scoped Voice Library. The shared renderer receives the authoritative owner ID from the queue-fetched project record and looks up the selected profile ID for that owner; it never binds one user's voice library to all jobs.

A shared worker can assemble the renderer with:

```python
from src.multimodal.config import build_local_ffmpeg_renderer

renderer = build_local_ffmpeg_renderer(assets)
```

Set SAQLAIN_TTS_ENABLED=1 and configure VOICE_LIBRARY_PATH to the same persistent file used by the workspace API/MCP process. The renderer applies scene speed through FFmpeg atempo filters from 0.25× to 4× after speech generation. The worker must run FFmpeg and the local SGLang-Omni service on the same trusted host/network; no service is launched automatically by the adapter.


## Local storyboard image generation

When `SAQLAIN_IMAGE_ENABLED=1`, the MCP tool `queue_storyboard_scene_image_generation` submits one scene's visual prompt to the trusted local ComfyUI API workflow. The prompt and optional negative prompt/seed are the only caller-controlled generation inputs; the workflow graph and node IDs come from an absolute deployment-owned JSON file exported in ComfyUI's API format. The worker polls ComfyUI history, validates the returned filename/subfolder/type, downloads the image through the local-only `/view` endpoint, stores it in the owner's private media store, and atomically places its asset ID first in the selected scene. The FFmpeg renderer then uses that image as the scene visual.

The reference model is FLUX.1-schnell (Apache-2.0 weights); ComfyUI itself is GPL-3.0. Both are installed separately on a compatible host. The ComfyUI server must bind to loopback, and the worker only connects to literal loopback IP addresses; redirects and environment proxies are disabled. Workflow files are trusted deployment configuration and must not be accepted from Telegram, MCP payloads or dashboard users. Generation is a queued background job, not a long-running synchronous Telegram request. A generated image must fit the current 5 MB private asset-store limit.


## Dashboard playback

Completed MP4/WebM exports can be played inline through the authenticated `GET /video/outputs/{output_id}/preview` route. It supports single byte-range requests so browser video controls can seek without downloading the full file. The existing `/download` endpoint remains for saving the file. Both routes verify output ownership and SHA-256 integrity; preview responses are private and non-cacheable.
