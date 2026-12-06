# Web workspace preview

Open `web/index.html` in a modern browser or publish the `web/` directory as a static site.

## Demo-mode features

- Responsive overview dashboard.
- Task creation, filtering and status updates.
- Local task and activity persistence through browser localStorage.
- Agent cards showing planned integrations.
- Mobile navigation and task dialog.

## Important data boundary

This is a front-end preview. It does not call the task API and does not connect to any AI agent. Tasks are stored only in the current browser profile and device. Clearing site data may remove them.

## Future secure API connection

The browser must not contain the task API bearer token. When a backend is deployed, connect the UI through a same-origin authenticated session or a server-side proxy. Do not paste API secrets into `app.js`, HTML, localStorage or a public static hosting configuration.

## Deployment

No website has been published by this commit. GitHub stores the source files; it does not automatically host this dashboard. Static hosting can serve the preview, but cloud task synchronization and agent execution require a separately deployed backend.


## Runtime monitoring panel

The dashboard now polls `GET /worker/health` and `GET /jobs/summary` every 10 seconds using same-origin credentials. It displays worker state, queue counts and a short recent-job feed. Recent job rendering escapes all API-provided text.

The static preview will show **NOT CONNECTED** until the endpoints are reachable. The API currently uses bearer-token authentication, so a real browser deployment must put a secure same-origin session/proxy in front of these routes and attach the server-held API credential. Never put the bearer token in browser JavaScript, HTML, localStorage or a public static-site setting. The dashboard does not bypass authentication and does not make cross-origin requests.

This monitoring panel does not make local demo tasks cloud-backed. Task creation and status editing remain browser-local until a separate authenticated task API UI integration is implemented.


## Server-backed task management

The dashboard now loads tasks from `GET /tasks`, creates them with `POST /tasks`, and updates status through `PATCH /tasks/{id}/status`. Task records are held in page memory after retrieval; task CRUD no longer reads or writes the browser's task localStorage key. The small activity feed remains browser-local and is not a server audit log.

The browser uses same-origin credentials and never sends or stores the API bearer token. A deployment must provide a same-origin authenticated session/proxy that validates the user and adds the server-held bearer credential when forwarding to the WSGI API. Without that layer, the dashboard reports the API as unavailable and does not silently create local-only tasks. This is not yet multi-user authorization: the current backend token maps to one configured actor, and the API task store is a shared prototype store.
