# Video rendering boundary

The repository defines a bounded render contract and queue integration, not a
deployed rendering service. `src/video/rendering.py` validates render budgets;
`src/video/render_queue.py` creates owner-scoped SQLite jobs and provides an
injectable queue adapter; `src/video/outputs.py` stores completed MP4/WebM
outputs privately with owner checks and SHA-256 integrity verification.

## Queue contract

A render job uses the reserved agent ID `video-renderer`. Its payload contains
only an opaque project ID, validated render budget and owner ID copied from
trusted server context. The worker host must register that agent as configured
or online and inject `QueuedVideoRenderAdapter` under that ID. The worker injects a reserved owner context from the authoritative SQLite job row; the adapter rejects any mismatch with the queued payload. It then re-fetches the project under that owner, reads referenced media through the owner-checked `MediaAssetStore`, and writes verified output to `RenderOutputStore`.

## Resource limits

Defaults are 720×1280, 24 fps, 900 seconds maximum project duration and
100,000,000 output bytes and 300 seconds of wall-clock time. Hard ceilings are 1920 pixels per dimension, 30 fps, 900 seconds of project duration, 250,000,000 output bytes and 1,800 seconds of wall-clock time. Width and height must be even.
The orchestration layer passes a cooperative wall-clock deadline through the heartbeat callback and checks it before and after rendering. A renderer must call that callback regularly. This cannot forcibly interrupt a blocked or malicious renderer; a production host must enforce a hard process/container timeout plus CPU/RAM limits, temporary-disk quotas, concurrency limits, codec allowlists and cleanup.

## Production adapter still required

A trusted host must inject a concrete Remotion/FFmpeg adapter and provide its
runtime dependencies. The adapter must not accept arbitrary commands or paths,
must heartbeat during long work, and must return output bytes and a supported
MIME type. This repository does not install Remotion or FFmpeg, launch a
renderer, expose a render endpoint, or provide a cloud runtime. CI uses a fake
renderer only; it does not validate real video output.
