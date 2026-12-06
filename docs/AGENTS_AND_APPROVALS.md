# Agent registry and approvals

This milestone adds two persistence components. Neither launches an agent nor performs the approved action.

## Agent registry

`src.agents.registry.AgentRegistry` stores agent metadata and an observed state:

- `planned`: design only; no integration configured.
- `configured`: connection details are configured but not health-verified.
- `online`: a successful health check has been observed.
- `offline`: a health check found the service unavailable.
- `error`: the last health check or integration failed.

The registry does not probe endpoints itself. A future health-check adapter must perform the probe and call `update_state` with the observation timestamp. Never set an agent to `online` merely because its configuration exists.

## Approval store

`src.approvals.store.ApprovalStore` stores requests for human decisions. Requests have a bounded expiry (1 minute to 7 days) and move from `pending` to exactly one terminal state: `approved`, `rejected` or `expired`.

A decision records the decision-maker identifier and timestamp. A pending request cannot be decided twice. Expired requests cannot be approved.

## Security boundary

- These stores do not execute actions after approval.
- They do not authenticate the decision-maker. A future API must authenticate the user and authorize access to the relevant workspace before calling `decide`.
- An `approved` record is an authorization decision record, not proof that an operation ran or succeeded.
- High-impact actions should be revalidated at execution time; approval must be bound to a specific action and its parameters before execution is implemented.
- Production deployment must use persistent private storage and an auditable identity mapping.
