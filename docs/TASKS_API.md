# Task management API

The task core stores task metadata; it does not execute commands or invoke agents.

## HTTP interface

A dependency-free WSGI application is available from `src.tasks.api.create_app(store, api_token)`.

Every route requires:
`Authorization: Bearer <API_TOKEN>`

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Service health |
| GET | `/tasks` | List tasks |
| POST | `/tasks` | Create a task |
| GET | `/tasks/{task_id}` | Retrieve one task |
| PATCH | `/tasks/{task_id}/status` | Update task status |

### Create task body

```json
{"title":"Research topic","description":"Collect reliable sources"}
```

### Update status body

```json
{"status":"running"}
```

Supported statuses: `queued`, `running`, `waiting_approval`, `completed`, `failed`, `cancelled`.

## MausBot approval-first task dispatch

The authenticated persistent workspace API also exposes `POST /mausbot/dispatch`. It uses MausBot's capability router to select a configured agent, creates an owner-scoped task and creates a human approval request. It does **not** start the agent or enqueue the job before approval.

Example body:

```json
{
  "title": "Review the repository",
  "task": "Inspect the project and report the main architecture risks.",
  "required_capabilities": ["coding"],
  "requested_agent": "opencode",
  "risk": "write",
  "data_classification": "internal"
}
```

Built-in dispatch-enabled agents are OpenCode, Hermes, Aider, OpenClaw and OpenHands. Any registered agent using the reviewed mcp-stdio protocol is also approval-gated and dispatchable. Their worker factories must be configured and their AgentRegistry state must be `configured` or `online`; other catalog entries remain non-executable until their adapters are implemented.

The response contains a task ID and an approval ID. A human then:
1. Approves it with `POST /approvals/{approval_id}/decision` and body `{"decision":"approved"}`.
2. Enqueues it with `POST /tasks/{task_id}/enqueue` and body `{"approval_id":"<approval-id>"}`.

The enqueue endpoint verifies the approval's owner, action and exact task/agent summary. The worker consumes the approval once before execution. The MCP `enqueue_assigned_workspace_task` tool uses the same approval ID contract; MCP cannot approve its own request.

## Security and deployment notes

- The API rejects requests without the bearer token.
- Request bodies are limited to 16 KiB.
- Responses disable caching.
- Deploy only behind HTTPS; do not expose the API token in browser JavaScript or commit it to Git.
- Use a persistent private data directory for the JSON store.
- This API is a metadata service, not a job runner. It has no shell, browser, file, agent or video execution capability.
- The repository does not yet include a production server entrypoint or hosting configuration.


## Private media uploads

- `GET /media/assets` — list safe metadata for the authenticated actor's private assets.
- `POST /media/assets` — stream raw binary media. Send `Content-Type`, URL-encoded `X-Filename`, exact `Content-Length`, and the raw file body. Do not send JSON/base64 to this route.
- The endpoint requires `media_asset_store` to be injected into `create_app(...)`. The owner comes from bearer-token authentication, never from request data.
- There is no default application-level byte ceiling for the streaming route. Set `MEDIA_ASSET_MAX_BYTES` to a positive integer to configure one; `0` means no application-level cap. WSGI server, reverse proxy, filesystem quota and worker limits still apply.
- The older MCP base64 upload tool remains capped at 5 MB and is intended for small media. See [MEDIA_UPLOADS.md](MEDIA_UPLOADS.md) for the request contract and security details.


## Multimodal media analysis

The authenticated workspace API can analyze a private media asset when a
`PerceptionService` is injected (the persistent workspace factory injects an
opt-in local provider router):

- `POST /media/assets/{asset_id}/analyze` — analyze an owned image, audio or video asset.
- JSON body may contain `prompt` (up to 4,000 characters) and `mode`.
- `mode` is `auto` by default. For audio, use `transcribe` (default) or
  `understand` for sound-event perception. Image/video use `auto`.
- The response includes `provider_id`, `model_id`, `analysis`, optional
  `transcript` and warnings.
- The asset ID is resolved against the authenticated actor's MediaAssetStore.
  The API does not accept arbitrary URLs or caller-supplied filesystem paths.
- All local providers are disabled by default. Enable the relevant
  `SAQLAIN_VISION_ENABLED`, `SAQLAIN_ASR_ENABLED` or
  `SAQLAIN_OMNI_ENABLED` setting and deploy the matching loopback model server.
  Without a compatible provider, the endpoint returns `503 local_model_unavailable`.
- Video analysis currently sends native video to a compatible Omni model unless
  a trusted VideoExtractor is injected. Model request-size/context limits still
  apply; large/long video file-based sampling is a future integration.


## Queued storyboard image generation

- `POST /video/projects/{project_id}/scenes/{scene_number}/image` queues a local ComfyUI image job when `SAQLAIN_IMAGE_ENABLED=1` is set in both the authenticated API process and the trusted worker environment.
- Optional JSON fields: `prompt_override`, `negative_prompt`, and `seed`. The workflow graph and node IDs are deployment-owned; callers cannot upload or modify the workflow.
- The API derives the owner from the authenticated bearer token and returns `202 Accepted` with safe job metadata. Poll `GET /jobs/{job_id}`; when completed, the generated asset is stored privately and attached to the selected scene.
- The storyboard editor exposes a **Generate scene image** action and refreshes the selected project when the background job completes.

The reserved `video-renderer` adapter is injected by the trusted worker factory, so the render endpoint does not require a synthetic per-owner AgentRegistry record. Queueing a render does not prove that a worker is currently running; monitor the returned job status.


## Private image previews

- `GET /media/assets/{asset_id}/preview` streams an owner-checked image response for the media library and storyboard preview panel.
- Only image MIME types up to 5 MB are served. The route re-reads and verifies the asset through `MediaAssetStore.read_bytes`, sets `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`, and does not create a public URL.
- Audio/video assets remain available for local analysis but are not exposed through this image-preview route.


## Private rendered video previews

- `GET /video/outputs/{output_id}/preview` streams an owner-checked rendered video inline for the dashboard player.
- The route supports a single HTTP byte range (`Range: bytes=start-end`, open-ended and suffix ranges) and returns `206 Partial Content` with `Content-Range`; invalid or unsatisfiable ranges return `416`.
- The output store verifies the saved SHA-256 digest before serving. Responses use private/no-store, nosniff and inline content headers; no public CDN or unauthenticated link is created.
- The existing `/download` route remains available for explicit downloads.
