# Video rendering boundary

The repository now defines a bounded render contract, not a deployed rendering
service. `src/video/rendering.py` validates owner-scoped project lookup and
render budgets, creates a minimal queue payload, and defines an injectable
renderer protocol. It never invokes FFmpeg, Remotion, a shell, or a subprocess.

## Queue contract

A render job payload contains only:
- `project_id`: opaque video project ID
- `render_budget`: validated preset, dimensions, frame rate, duration ceiling,
  and output-byte ceiling

The project must be retrieved again by the worker using the authenticated
owner context. Never trust a project object or asset path supplied by a client.
Asset bytes should be provided through an owner-checked callback backed by
`MediaAssetStore.read_bytes`, not arbitrary filesystem paths.

## Resource limits

Defaults are 720×1280, 24 fps, 900 seconds maximum project duration and
100,000,000 output bytes. Hard ceilings are 1920 pixels per dimension, 30 fps,
900 seconds and 250,000,000 output bytes. Width and height must be even.
These are application-level budgets; a production renderer must additionally
enforce wall-clock timeout, CPU/RAM limits, temporary-disk quotas, concurrency
limits, codec allowlists, output validation and cleanup.

## Production adapter still required

A trusted host must inject a concrete Remotion/FFmpeg adapter and provide its
runtime dependencies. The adapter must not accept arbitrary commands or paths,
must heartbeat during long work, and must publish output into private
owner-scoped storage. The current repository does not install Remotion or
FFmpeg, launch a renderer, expose a render endpoint, or provide a cloud runtime.
A passing fake-renderer test verifies the contract only, not real video output.
