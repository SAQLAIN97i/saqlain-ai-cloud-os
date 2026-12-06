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
- Video analysis sends native video to a compatible Omni model by default. To
  enable bounded-memory frame/audio sampling for large files, set
  `SAQLAIN_VIDEO_EXTRACTOR_ENABLED=1` and install trusted FFmpeg/FFprobe on the
  host. The sampler extracts up to 12 evenly spaced frames and the first 30
  seconds of audio by default; warnings disclose partial audio coverage. The
  original video is copied to private temporary storage in chunks and is not
  loaded into RAM. Model request-size/context limits still apply.
