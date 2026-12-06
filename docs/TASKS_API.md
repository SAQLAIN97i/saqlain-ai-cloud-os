# Task management core

The first workspace milestone adds a persistent task metadata store.

## Current functions

- Create a task with a title and optional description.
- List all tasks.
- Retrieve a task by ID.
- Update a task's lifecycle status.
- Persist task metadata in a JSON file using atomic replacement.

## Status values

- `queued`
- `running`
- `waiting_approval`
- `completed`
- `failed`
- `cancelled`

## Safety boundary

This component stores task records only. It does not execute shell commands, invoke Hermes, start browser sessions, access user files or render videos. Those capabilities require separate adapters, authorization and approval controls.

## Storage

The store accepts a path from its caller. Production deployment must choose a persistent writable location and protect it from public access. The default repository ignores the `data/` directory so runtime task data is not committed to Git.
