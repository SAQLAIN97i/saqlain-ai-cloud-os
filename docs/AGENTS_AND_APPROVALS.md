# Agent registry, assignment and approvals

This milestone adds persistent metadata and authenticated human-decision endpoints. It still does not launch agents or execute approved actions.

## Agent registry and assignment

`src.agents.registry.AgentRegistry` stores agent metadata and an observed state:

- `planned`: design only; no integration configured.
- `configured`: connection details are configured but not health-verified.
- `online`: a successful health check has been observed.
- `offline`: a health check found the service unavailable.
- `error`: the last health check or integration failed.

The registry does not probe endpoints itself. A future health-check adapter must perform the probe and call `update_state` with the observation timestamp. Never set an agent to `online` merely because its configuration exists.

Tasks now have an optional `assigned_agent_id`. The authenticated API accepts `PATCH /tasks/{task_id}/assignment` with an `agent_id`. Assignment is permitted only when that agent is registered and its recorded state is `configured` or `online`. Assignment is metadata only: it does not dispatch work or prove that an agent is reachable.

## Approval lifecycle and authenticated decisions

`src.approvals.store.ApprovalStore` stores requests for human decisions. Requests have a bounded expiry (1 minute to 7 days) and move from `pending` to exactly one terminal state: `approved`, `rejected` or `expired`.

The authenticated WSGI API adds:

- `GET /approvals/pending` — list unexpired pending requests.
- `POST /approvals/{approval_id}/decision` with JSON `{"decision":"approved"}` or `{"decision":"rejected"}`.

The decision-maker is taken from the server-side `authenticated_actor` configuration passed to `create_app`; a client-supplied `decided_by` field is ignored. All routes require the configured bearer token. Use HTTPS in any real deployment and keep the token secret.

## Identity and production boundary

This first API uses one bearer token mapped to one server-configured actor. It is suitable for a controlled single-user prototype, not a multi-user production identity system. Do not share the token with agents or expose it in browser code. A production system needs per-user credentials, secure token storage/rotation, workspace authorization, audit logging and rate limiting.

An approved record is an authorization decision record, not proof that an operation ran or succeeded. High-impact actions must be revalidated at execution time, and approval must be bound to the exact action and parameters before execution is implemented.

## Still not implemented

- No agent runtime or task dispatcher is connected.
- Agent states are not live health checks.
- Approval decisions do not execute actions.
- No HTTPS service is deployed by this repository.
- Production deployment must use persistent private storage and an auditable identity mapping.


## Task dispatch boundary (prototype)

`src.tasks.dispatcher.TaskDispatcher` adds a narrow hand-off boundary. Before calling an injected adapter it verifies that the task exists, is queued, has an assigned agent, the agent is registered and marked `configured` or `online`, and an adapter has been explicitly supplied for that agent ID.

The dispatcher changes the task to `running` before invoking the adapter. If the adapter raises or returns an invalid result, the task is marked `failed`. The adapter receives a copy of the task record.

This is not yet a production queue or execution service:

- No real agent adapters are included or registered by default.
- No shell, browser, coding model, video renderer or network calls are performed by this module.
- The dispatcher is a synchronous in-process prototype; it has no durable job queue, worker lease, retry policy, idempotency key or crash recovery.
- A process crash after marking a task running can leave it stuck; production dispatch needs leases and recovery.
- Concurrent dispatch attempts need an atomic claim/compare-and-set operation before multi-worker deployment.
- Adapter credentials and per-agent permissions must be managed by the host runtime, never stored in task records.


## Persistent queue, worker leases and retries

`TaskStore` now includes queue operations:

- `claim_next(worker_id, lease_seconds, max_attempts)` claims the next assigned queued task and records a bounded lease.
- `heartbeat(task_id, worker_id, lease_seconds)` extends a live lease only for its current owner.
- `finish(task_id, worker_id, success, error)` completes work, requeues a failed attempt while retries remain, or marks it failed after the configured attempt limit.
- A later claim pass detects expired worker leases. It requeues the task if attempts remain, or marks it failed when the attempt limit is exhausted.

Lease ownership is checked before heartbeat and finish, so a different worker cannot complete another worker's active task. Queue state is persisted in the task JSON file and survives application restarts.

### Important deployment boundary

This is a single-process prototype. The store uses a Python thread lock and atomic file replacement, not a cross-process transaction or compare-and-set. Two separate worker processes can race to claim the same task. Do not run multiple independent workers against this JSON store. Before scaling, migrate queue operations to a transactional database (for example PostgreSQL) with row-level locking or atomic conditional updates, and add worker leases/heartbeat monitoring, a recovery scheduler, idempotency keys and a durable execution log.

The existing synchronous `TaskDispatcher` is still a separate adapter hand-off prototype; it does not run through this lease queue yet. No background worker, scheduler, real specialist adapter or cloud runtime is started by this change.


## Transactional SQLite job queue

A separate queue implementation is available at `src.jobs.sqlite_queue.SQLiteJobQueue`. It uses Python's standard-library SQLite module and provides:

- Durable job records containing task/agent identifiers and JSON payload metadata.
- Atomic claims inside `BEGIN IMMEDIATE` transactions, with worker ownership and bounded leases.
- Owner-checked heartbeats and completion/failure acknowledgement.
- Retry limits and expired-lease recovery during subsequent claims.
- Queued-job cancellation and bounded listing.

Example initialization:

```python
from src.jobs.sqlite_queue import SQLiteJobQueue

queue = SQLiteJobQueue("./data/jobs.sqlite3")
job = queue.enqueue("task-id", "research", {"title": "Research a topic"})
claimed = queue.claim_next("worker-1", lease_seconds=60)
# Execute only through a separately authorized adapter.
queue.finish(claimed["id"], "worker-1", success=True)
```

SQLite serializes competing claim transactions for workers sharing the same database file on one host. The test suite exercises simultaneous worker claims. This is not a distributed multi-host queue: use a managed transactional database and an explicit coordination design for multiple hosts. SQLite WAL also requires a filesystem with appropriate local locking semantics; do not assume arbitrary network filesystems are safe.

The SQLite queue is currently a standalone queue component. It is not yet wired into the task API, MCP tools, task dispatcher or a running worker loop. Enqueueing a job does not execute it. External side effects still require idempotency keys and adapter-level safeguards.


## Task API and MCP queue integration

The authenticated workspace API accepts `POST /tasks/{task_id}/enqueue` when configured with both an `AgentRegistry` and a `SQLiteJobQueue`. It verifies that the task is still queued, has an assigned agent, and that the agent is registered and marked `configured` or `online`. It then creates or returns the active queue job and responds with HTTP 202.

The MCP server exposes:

- `enqueue_assigned_workspace_task(task_id)` — apply the same task/agent readiness checks and enqueue the assigned task.
- `list_workspace_jobs(status="", limit=100)` — inspect queue metadata.

Set `JOB_QUEUE_PATH` to select the SQLite database path. The default is `data/jobs.sqlite3`. The SQLite queue enforces at most one active (queued or running) job per task, making repeated enqueue requests return the existing active job instead of creating duplicate active jobs.

Enqueueing does not change the task's lifecycle status and does not execute an agent. The queue payload is a snapshot of task metadata. A future worker must claim the job, revalidate authorization and agent readiness, execute through a constrained adapter, heartbeat while working, and acknowledge the result. The task record and job record are not yet reconciled automatically after worker completion.


## Constrained SQLite queue worker (prototype)

`src.jobs.worker.Worker` claims at most one job per `run_once()` call. It rechecks the registered agent state (`configured` or `online`) and requires an explicitly injected adapter keyed by agent ID. No adapter is dynamically loaded. The worker itself contains no shell, browser, network, model, or video execution implementation.

An adapter implements `execute(payload, heartbeat)` and returns a dictionary of result metadata. It may call the heartbeat callback during long work; a false result means the worker no longer owns a valid lease. The worker acknowledges success only while it still owns a valid lease. Adapter exceptions and invalid result types are converted into bounded error labels and sent through the queue retry policy; exception messages are not exposed in job records.

Run one processing pass from a trusted host application by constructing `Worker(queue, agents, adapters, worker_id)` and calling `run_once()`. A host may schedule repeated calls, but no daemon/service runner is bundled.

**Limitations:** this is a synchronous worker framework, not a production sandbox. Adapter code is trusted host code and can perform arbitrary actions; only inject adapters you control. A lease can expire while an adapter is performing an external side effect, so adapters must implement their own idempotency. A process crash may leave a job running until lease expiry. Task lifecycle status is not yet synchronized automatically with queue job status. There is no worker authentication protocol, process supervisor, distributed queue, resource isolation, or live specialist-agent adapter.


## Worker-to-task lifecycle synchronization

The worker accepts an optional `TaskStore` dependency. When supplied, it mirrors queue state into the corresponding workspace task:

- On claim: task becomes `running`.
- On successful job acknowledgement: task becomes `completed`.
- On a retryable adapter failure: job is requeued and task returns to `queued`.
- On exhausted retries: task becomes `failed`.
- If the lease has been lost, the worker reads the current job state and mirrors that state rather than claiming success.

This is best-effort synchronization across two separate stores (SQLite job queue and JSON task store), not a distributed transaction. A process crash between queue and task writes can leave them temporarily inconsistent. A future migration should put task and job lifecycle records in one transactional database or use a durable reconciliation process. The worker does not automatically execute again after a retry; the host must call `run_once()` again.


## Polling worker supervisor

`src.jobs.supervisor.WorkerSupervisor` wraps the synchronous worker in a controlled polling loop. It supports a bounded idle wait, an optional maximum number of processed jobs, a thread-safe health snapshot, and graceful stop through a `threading.Event` or `stop()`.

Example:

```python
from src.jobs.supervisor import WorkerSupervisor

supervisor = WorkerSupervisor(worker, idle_poll_seconds=2)
try:
    supervisor.run()  # runs until stop() is requested
finally:
    supervisor.stop()
```

The health snapshot reports poll count, jobs seen, completed jobs, requeued/failed jobs, worker exceptions, last poll time and last observed job status. Exception messages are not placed in health data. Worker exceptions are counted and the loop continues after the configured idle wait.

**Operational boundary:** this is an in-process loop, not a process manager. It does not daemonize, restart a crashed Python process, enforce CPU/memory limits, terminate an active adapter on shutdown, or provide a network health endpoint. Graceful stop takes effect between worker calls; an adapter must cooperate with its own cancellation and heartbeat contract. Run it only inside a trusted host process with persistent storage.


## Authenticated worker and queue monitoring API

When configured with a `job_queue` and `worker_supervisor`, the workspace WSGI API exposes:

- `GET /worker/health` — current in-process supervisor state and counters.
- `GET /jobs/summary` — queue totals by status and recent job metadata.

Both endpoints inherit the API's bearer-token authentication. Queue monitoring deliberately omits job payloads and lease-owner details so prompts and worker ownership data are not exposed through the dashboard API. Recent job records include identifiers, agent/task IDs, status, attempt counts, bounded error labels and timestamps.

If the corresponding dependency is not configured, the endpoint returns HTTP 503. These are live in-memory supervisor counters and a SQLite snapshot, not a distributed monitoring service. The API does not start or control the supervisor. Protect the API with HTTPS, keep bearer credentials server-side, and avoid exposing raw exception text or sensitive task content in monitoring data.


## Multi-actor credential identity foundation

`src.auth.identity.TokenAuthenticator` can map multiple high-entropy bearer credentials to server-defined `Actor` identities and roles. The WSGI API accepts this authenticator through its optional `token_authenticator` argument; when supplied, unknown credentials are rejected and approval decisions record the actor resolved from the credential rather than a caller-provided identity.

This is only an authentication primitive for trusted server-side integration. It is not a browser login, cookie session, token-issuance or revocation service. **It does not yet isolate task, job, agent or approval reads/writes by tenant.** Existing task and queue stores remain shared across authenticated actors. Do not issue multiple user credentials for production access until tenant ownership checks and storage isolation are implemented. The legacy single-token mode remains available for existing deployments and tests.


## Task tenant ownership

Task records now carry an `owner_id`. The authenticated WSGI API supplies the server-resolved actor ID for task creation, listing, retrieval, status changes, agent assignment and enqueue lookup. A user requesting another actor's task receives the same not-found response as for a missing task. Older task records without an owner are treated as `system:legacy` and are not visible through actor-scoped API requests. Internal store calls may omit `owner_id` for trusted worker/MCP operations; those internal interfaces must not be exposed directly to untrusted clients.

**Isolation is currently task-API scoped, not full workspace multi-tenancy.** Approval listing/decisions, agent registry, worker/queue monitoring and job listing are still shared/global surfaces. The current queue schema does not persist a tenant owner, and the dashboard monitor returns global aggregate metadata. Do not grant untrusted users access to those endpoints until ownership is enforced there too. A single bearer credential still maps to one actor unless the multi-actor authenticator is configured.


## Approval tenant ownership

Approval records now carry an `owner_id`. The authenticated API supports `POST /approvals`, derives the owner and requester from the server-resolved actor, scopes `GET /approvals/pending` to that actor, and scopes `POST /approvals/{id}/decision` so another actor receives 404. Caller-supplied requester/owner/decision-maker identity is not trusted.

Approval records created by older versions without an owner are treated as `system:legacy` and are not visible through actor-scoped API requests. Trusted internal store/MCP calls may still use unscoped methods; do not expose those methods directly to untrusted clients. The MCP approval tools currently use this trusted internal path and do not yet carry an end-user tenant context.

This milestone isolates the approval HTTP API only. Agent registry and job/worker monitoring remain shared, and the task API still requires an additional audit of every task lookup path before production multi-tenant use.


## Job queue tenant ownership

SQLite job rows now include `owner_id`. New jobs submitted by the authenticated task API inherit the server-resolved actor; the client cannot choose the owner. API queue monitoring filters aggregate counts and recent job metadata by that actor. Internal queue methods accept optional owner filters while trusted worker and MCP code may continue to use unscoped operations.

Existing SQLite databases are migrated in place with legacy rows assigned to `system:legacy`, keeping them out of user-scoped monitoring. Worker claims remain shared across owners by design: this is one internal execution pool, not a tenant-facing listing API. Worker identity, adapter isolation and per-tenant execution quotas are not implemented. Agent registry metadata remains shared and is the next isolation boundary to address.


## Agent registry tenant ownership

Agent records now include `owner_id`. The authenticated API provides `GET /agents` and `POST /agents`; creation derives ownership from the server-resolved actor, never from request JSON. Task assignment and enqueue readiness checks search only that actor's agents. The registry supports owner-filtered listing and owner-checked state updates for trusted health-check integrations. Existing records without an owner are treated as `system:legacy`.

The worker resolves an agent from the job's owner scope, preventing a job from accidentally binding to another tenant's agent with the same local agent ID. Internal MCP tools remain trusted, unscoped operations and must not be exposed directly to end users until an authenticated tenant context is added. Agent state still requires a trusted health-check/admin integration; registering an agent leaves it in `planned` state and does not make it executable.


## Tenant-aware MCP tools

The MCP server reads `SAQLAIN_ACTOR_ID` from trusted process environment (default `system:legacy`) and scopes task reads/writes, agent listing, approval creation/listing and job enqueue/listing to that actor. Approval requester identity is derived from this setting; the tool no longer accepts a caller-supplied requester. Tool arguments cannot select or override the tenant.

This is process-level identity injection, not MCP client authentication. Run a separate server process with trusted environment configuration per tenant, and do not share a process with untrusted callers or let callers modify its environment. Use separate storage paths where data-at-rest separation is required. The legacy default intentionally sees only legacy-owned records; configure an explicit actor ID for a user workspace.
