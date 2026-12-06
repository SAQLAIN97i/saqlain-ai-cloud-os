# Streaming media uploads

## Why this exists

The legacy MCP `upload_media_asset` tool accepts base64 JSON and intentionally
keeps its payload small (5 MB). It remains useful for small images and clips,
but base64 encoding expands the request and requires the whole file to be held
in memory. Do not use it for large video files.

The authenticated workspace API accepts raw binary uploads and writes them to
private storage incrementally. The streaming store has no default
application-level byte ceiling. Deployments may set an optional byte limit,
while the reverse proxy, WSGI server, disk quota and worker resource policy
remain responsible for infrastructure protection.

## Endpoint

`POST /media/assets`

Required headers:

- `Authorization: Bearer <workspace token>`
- `Content-Type: image/jpeg | image/png | image/webp | image/gif | audio/mpeg | audio/wav | audio/ogg | audio/mp4 | video/mp4 | video/webm`
- `X-Filename: <simple filename>`
- `Content-Length: <exact number of bytes>`

The request body is the raw media file, not JSON and not base64. The API
returns `201 Created` with an opaque asset ID and safe metadata. The actor
identity comes only from the authenticated token mapping; clients cannot
supply an owner ID.

Example:

```bash
curl --fail-with-body \
  -X POST "https://YOUR-WORKSPACE/media/assets" \
  -H "Authorization: Bearer $WORKSPACE_TOKEN" \
  -H "Content-Type: video/mp4" \
  -H "X-Filename: sample-video.mp4" \
  --data-binary "@sample-video.mp4"
```

## Size policy

- `MEDIA_ASSET_MAX_BYTES=0` (default): no application-level upload byte cap.
- Set a positive integer to enforce a deployment-specific maximum.
- The streaming store hashes and writes in 1 MiB chunks; it does not buffer the
  entire upload in RAM.
- The older base64 MCP upload tool remains capped at 5 MB.
- A no-cap application setting does **not** override reverse-proxy request
  limits, WSGI server limits, filesystem quotas, available disk space, or
  model-server input limits. Configure those deliberately and monitor usage.

## Integrity and privacy

- The upload route requires workspace authentication.
- Filenames are validated and cannot contain path separators.
- MIME type must be on the media allowlist and the initial file signature must
  match the declared type.
- Bytes are written to a temporary file, SHA-256 is calculated incrementally,
  and the final asset is atomically moved into owner-scoped private storage.
- The asset index is updated only after the file is complete. Failed or
  truncated uploads remove their temporary file.
- Index mutations use a process-local thread lock and a POSIX file lock, while
  the large network stream is staged outside the index critical section.
  Shared/network filesystems must be checked for reliable `flock` semantics;
  prefer a local persistent filesystem or move the index to a transactional
  database for multi-host deployments.
- Reads still verify file size and SHA-256 before returning bytes.
- Storyboard create/update validates every referenced media asset against the
  authenticated actor before saving.

This adds large-file ingestion, not unlimited model context. A perception
provider may impose a separate request-size limit, and long videos should be
sampled or decoded by a trusted video-analysis worker before being sent to a
model. No public media URL or CDN is created by this endpoint.


## Private image previews

The authenticated workspace API exposes `GET /media/assets/{asset_id}/preview` for image assets only. It verifies the owner and SHA-256 integrity again before returning bytes, refuses images over 5 MB, and sends private/no-store and nosniff headers. The dashboard creates an in-memory object URL and revokes the previous preview when another image is selected. No image is exposed through a public URL or CDN.
