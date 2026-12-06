# Hermes to Saqlain workspace MCP adapter

This repository contains a small MCP server exposing workspace task metadata operations.

## Exposed tools

- list_workspace_tasks: read task records.
- get_workspace_task: read one task.
- create_workspace_task: create a queued task record.
- update_workspace_task_status: change the stored status value.

These tools do not run shell commands, start agents, access arbitrary files, browse the web or render video.

## Requirements

- Python 3.11 or newer.
- Install the official MCP Python SDK v2 line:

    python -m pip install -r requirements-mcp.txt

The official SDK v2 uses MCPServer and supports stdio and Streamable HTTP transports. Hermes supports stdio and remote HTTP MCP servers. This first adapter intentionally uses stdio for a same-host prototype.

## Run the server manually

From the repository root:

    TASK_STORE_PATH=./data/tasks.json python -m src.tasks.mcp_server

The process waits for MCP protocol messages on stdin/stdout. Do not type commands into its terminal after it starts. Logs must go to stderr, not stdout.

## Hermes configuration example

Add this under mcp_servers in ~/.hermes/config.yaml. Replace the path with the absolute path to this repository on the machine running Hermes:

    mcp_servers:
      saqlain_workspace:
        command: "python"
        args:
          - "-m"
          - "src.tasks.mcp_server"
        env:
          TASK_STORE_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/tasks.json"
          PYTHONPATH: "/absolute/path/to/saqlain-ai-cloud-os"
        enabled: true
        timeout: 30
        connect_timeout: 30
        trust: "untrusted"
        tools:
          include:
            - list_workspace_tasks
            - get_workspace_task
            - create_workspace_task
            - update_workspace_task_status
          resources: false
          prompts: false

Hermes trust=untrusted is intentional: write-capable MCP calls should require the normal user approval surface. Tool annotations are behavioural hints, not a substitute for authorization.

## Verify in Hermes

After installing the dependency and restarting Hermes, inspect its MCP tools/status and confirm the four tools are registered. Then test a harmless list operation, create a dummy task, and inspect it. Verify that a write operation triggers approval under the chosen Hermes approval configuration.

## Data and runtime caveats

- The MCP server and Hermes must run on the same machine for this stdio example.
- The JSON task file must be on persistent storage if task records must survive restarts.
- This is not a remote MCP endpoint and does not work by itself on Telegram Serverless.
- The browser dashboard still uses localStorage and is not connected to this MCP server or the REST API.
- Do not expose a bearer token in the browser. A future remote deployment needs a separately designed authenticated HTTP MCP transport and user identity model.
- No Hermes process has been installed or launched by this repository change.
