# Web workspace preview

Open `web/index.html` in a modern browser or publish the `web/` directory as a static site.

## Workspace features

- Responsive overview dashboard and mobile navigation.
- Task filtering and status updates.
- Browser-local activity feed.
- Agent cards showing planned integrations.
- Server-backed task loading, creation and status updates when the authenticated API is reachable.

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
