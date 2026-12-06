# Web workspace preview

Open `web/index.html` in a modern browser or publish the `web/` directory as a static site.

## Workspace features

- Responsive overview dashboard and mobile navigation.
- Task filtering and status updates.
- Browser-local activity feed.
- Agent cards showing planned integrations.
- Server-backed task loading, creation and status updates when the authenticated API is reachable.
- Voice Library form for private MOSS-TTS reference samples, reusable voice profiles and per-scene storyboard voice assignment.

## Important data boundary

The dashboard is a front-end application, not a deployed service. It connects to same-origin API routes but does not authenticate users itself or connect directly to an AI agent. When the API is unavailable, it shows an unavailable state and does not silently switch to local task storage.

## Deployment

No website has been published by this commit. GitHub stores the source files; it does not automatically host this dashboard. Static hosting can serve the preview, but cloud task synchronization and agent execution require a separately deployed backend.


## Runtime monitoring panel

The dashboard now polls `GET /worker/health` and `GET /jobs/summary` every 10 seconds using same-origin credentials. It displays worker state, queue counts and a short recent-job feed. Recent job rendering escapes all API-provided text.

The static preview will show **NOT CONNECTED** until the endpoints are reachable. The API currently uses bearer-token authentication, so a real browser deployment must put a secure same-origin session/proxy in front of these routes and attach the server-held API credential. Never put the bearer token in browser JavaScript, HTML, localStorage or a public static-site setting. The dashboard does not bypass authentication and does not make cross-origin requests.

The monitoring panel and task UI both depend on the same-origin authenticated backend/proxy. Monitoring and task API availability are separate checks; a working monitor does not by itself prove that task CRUD is available.


## Server-backed task management

The dashboard now loads tasks from `GET /tasks`, creates them with `POST /tasks`, and updates status through `PATCH /tasks/{id}/status`. Task records are held in page memory after retrieval; task CRUD no longer reads or writes the browser's task localStorage key. The small activity feed remains browser-local and is not a server audit log.

The browser uses same-origin credentials and never sends or stores the API bearer token. A deployment must provide a same-origin authenticated session/proxy that validates the user and adds the server-held bearer credential when forwarding to the WSGI API. Without that layer, the dashboard reports the API as unavailable and does not silently create local-only tasks. This is not yet multi-user authorization: the current backend token maps to one configured actor, and the API task store is a shared prototype store.


## Refresh and control behavior

When the task API is connected, the dashboard refreshes the server task list every 15 seconds. Task creation and status controls remain disabled while the API is unavailable. A failed status update triggers a server refresh rather than treating an optimistic browser edit as authoritative.


## Private MOSS voice library

The Voice Library dashboard uses the authenticated same-origin API:

- `GET /video/voices/profiles` lists the current actor's saved MOSS voice profiles.
- `POST /video/voices/profiles` uploads one reference audio sample (WAV/MP3/OGG/M4A, up to the media store's 5 MB asset limit) with its exact transcript, language and optional style instructions, then creates a private profile.
- `DELETE /video/voices/profiles/{profile_id}` removes an unused profile. Deletion is rejected while an owned storyboard scene references it; the source audio is retained even after profile deletion.

When constructing `create_app`, pass `MediaAssetStore(MEDIA_ASSETS_ROOT)`, `VoiceLibraryStore(VOICE_LIBRARY_PATH, media_asset_store)` and the same `VideoProjectStore` used by the render worker. The worker's `build_local_tts_renderer_adapter` must use the same media-asset and voice-library paths so scene profile IDs resolve to the correct private reference audio. The API's ordinary JSON body limit remains 16 KB; the dedicated voice-upload route has a 7 MB JSON envelope to accommodate base64 encoding of a 5 MB sample.

The browser never calls the TTS inference server directly and never receives the reference audio back. A secure same-origin session/proxy is still required; do not put the backend bearer token in browser code.


## Private media library and multimodal analysis

The Media Library uses raw streaming uploads rather than JSON/base64:

- `POST /media/assets` accepts the binary file body, MIME type and URL-encoded `X-Filename` header.
- `GET /media/assets` lists the current actor's private assets.
- `DELETE /media/assets/{asset_id}` deletes an asset only when no voice profile or storyboard scene references it.
- `MEDIA_ASSET_MAX_BYTES=0` disables the application-level upload cap; reverse-proxy, WSGI-host and storage quotas still apply. Set a positive byte count to enforce an application cap.

The dashboard Multimodal Studio selects an already uploaded private asset and calls:

- `GET /multimodal/providers` to list configured local provider IDs and declared capabilities. This is configuration discovery, not a live health probe.
- `POST /multimodal/analyze` with `kind` (`image`, `audio`, `video`), owned `asset_id`, prompt and optional audio `transcribe` flag.

The workspace API factory builds a local-only `PerceptionService` from the providers explicitly enabled in the environment. Image requests can route to Qwen3-VL, speech transcription to Qwen3-ASR, and audio-event/native video understanding to Qwen3-Omni. If no compatible local model is enabled or reachable, the API fails closed. Uploaded media is not sent to a hosted provider by default.

## Reference authenticated WSGI deployment

The repository includes `src.deployment.workspace_api:application`. It lazily constructs persistent task, approval, agent, SQLite queue, video project, media asset, voice library, render-output and local multimodal services under one shared data root.

Configure either:

- `SAQLAIN_API_TOKEN` (at least 32 random characters) plus `SAQLAIN_ACTOR_ID` for a single actor; or
- `SAQLAIN_API_CREDENTIALS_JSON`, a server-side JSON mapping of long random bearer tokens to `{ "actor_id": "...", "role": "user|admin|service" }` for multiple actors.

The API factory maps credentials to server-defined actors with `TokenAuthenticator`. The browser must never receive these bearer tokens. Put the WSGI app behind a secure same-origin session/authentication proxy that injects the server-held token, and use HTTPS externally. Set `SAQLAIN_DATA_DIR` identically for the API, MCP process and video worker; all explicit store path overrides must be absolute and identical across processes.

Example WSGI target (install a WSGI server such as Gunicorn on the host):

```sh
export SAQLAIN_DATA_DIR=/var/lib/saqlain-ai-cloud-os
export SAQLAIN_API_TOKEN='<long-random-secret>'
export SAQLAIN_ACTOR_ID='owner:saqlain'
export SAQLAIN_WORKER_FACTORY=src.deployment.video_worker:build_supervisor
gunicorn --workers 1 src.deployment.workspace_api:application --bind 127.0.0.1:8080
```

Run the dedicated worker separately with the same environment and data root:

```sh
python -m src.jobs.runner
```

Use one WSGI process while the task metadata store remains JSON-backed; the SQLite job queue is transactional, but the JSON task store does not provide cross-process write locking. Provision the data directory for the service account and keep the WSGI app on a private interface behind the authenticated proxy. This is a reference factory, not a deployed service.
