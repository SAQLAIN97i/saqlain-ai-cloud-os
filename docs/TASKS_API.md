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
