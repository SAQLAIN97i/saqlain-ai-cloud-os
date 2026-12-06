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

Defaults are 720×1280, 24 fps and 900 seconds maximum project duration. Hard ceilings are 1920 pixels per dimension, 30 fps and 900 seconds of project duration. Width and height must be even. There is **no application-level output byte ceiling** and **no wall-clock timeout for rendering**: output size is constrained by available storage and any limits imposed by the host/platform. A render may run as long as needed, and may produce a file larger than 250 MB. The renderer must continue calling the heartbeat callback so the worker can renew its queue lease. This does not remove practical CPU/RAM, temporary-disk, concurrency or host-level safety requirements.

## Production adapter still required

A trusted host must inject a concrete Remotion/FFmpeg adapter and provide its
runtime dependencies. The adapter must not accept arbitrary commands or paths,
must heartbeat during long work, and must return output bytes and a supported
MIME type. This repository does not install Remotion or FFmpeg, launch a
renderer, expose a render endpoint, or provide a cloud runtime. CI uses a fake
renderer only; it does not validate real video output.
