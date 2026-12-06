# Hermes to Saqlain workspace MCP adapter

This repository contains a tenant-scoped MCP server exposing task, agent, approval-request, memory, private-file, browser, coding-inspection, media, voice and storyboard tools. The local Hermes CLI adapter and dedicated worker factory can launch a preinstalled Hermes process, but remain disabled until the host is configured.

## Exposed tools

- `list_workspace_tasks`, `get_workspace_task`: read task records.
- `create_workspace_task`, `update_workspace_task_status`: manage task metadata only.
- `list_workspace_agents`: read registered agent metadata and recorded states.
- `create_approval_request`, `list_pending_approval_requests`: create and inspect pending human-approval records.
- `save_workspace_memory`, `search_workspace_memory`, `list_workspace_memories`, `delete_workspace_memory`: manage explicit persistent workspace notes scoped to the server-configured actor.
- `save_workspace_file`, `list_workspace_files`, `read_workspace_file`, `delete_workspace_file`: manage bounded UTF-8 text files in the actor’s private workspace directory.
- `browser_navigate`, `browser_read_page`, `browser_click`, `browser_fill`: controlled browser actions through a trusted runtime injected by the host process.
- `inspect_project_file`, `propose_project_edit`: bounded coding-workspace inspection and unified-diff proposals. They do not write files or execute code.
- `create_video_project`, `list_video_projects`, `get_video_project`: create and retrieve validated, owner-scoped video storyboards.
- `upload_media_asset`, `list_media_assets`, `read_media_asset`, `delete_media_asset`: private media storage for supported image, audio and video formats.
- `list_multimodal_providers`, `analyze_image_asset`, `transcribe_audio_asset`, `understand_audio_asset`, `analyze_video_asset`: local model discovery and owner-scoped image, speech, audio-event and uploaded-video understanding.
- `create_voice_profile`, `list_voice_profiles`, `delete_voice_profile`: private multi-voice library; a profile references an owned audio asset and exact transcript. Deleting a profile is blocked while any owned storyboard scene uses it. Once unused, deleting a profile does not delete its source audio; referenced audio cannot be deleted until all profiles using it are removed.
- `update_video_project`: update an owned storyboard and assign a saved voice profile ID to each scene.
- `queue_video_render`, `list_render_outputs`: enqueue an owner-scoped render job and list private output metadata. Raw output bytes are not exposed through MCP.

The MCP server reads a server-configured tenant identity from `SAQLAIN_ACTOR_ID` (default: `system:legacy`). Every task, agent, approval and job tool is scoped to that identity; tools never accept a caller-supplied owner ID. Run a separate MCP process and separate environment configuration per tenant. The environment value is trusted deployment configuration, not user authentication. Do not share one process across untrusted users or allow users to alter its environment.

The MCP server deliberately does not expose an approval-decision tool. A model must not approve its own requested actions. OpenCode, Hermes, Aider, OpenClaw, OpenHands and registered mcp-stdio agent task enqueue require an approved, exact task-bound approval ID; the worker consumes it once before execution. Human decisions remain in the authenticated workspace API. These tools do not run shell commands, start agents, access arbitrary files or browse the web. Video rendering and scene-image generation are queued background jobs; the MCP call does not run a media model or renderer synchronously. Multimodal tools read only the current actor's opaque media asset IDs and call explicitly enabled loopback model endpoints; all model integrations are disabled by default.

## Requirements

- Python 3.11 or newer.
- Install the official MCP Python SDK v2 line:

    python -m pip install -r requirements-mcp.txt

The official SDK v2 uses MCPServer and supports stdio and Streamable HTTP transports. Hermes supports stdio and remote HTTP MCP servers. This first adapter intentionally uses stdio for a same-host prototype.

## Run the server manually

From the repository root:

    TASK_STORE_PATH=./data/tasks.json AGENT_REGISTRY_PATH=./data/agents.json APPROVAL_STORE_PATH=./data/approvals.json MEMORY_STORE_PATH=./data/memory.json WORKSPACE_FILES_ROOT=./data/workspace-files BROWSER_ALLOWED_DOMAINS=example.com,docs.example.com CODING_WORKSPACE_ROOT=/absolute/path/to/project VIDEO_PROJECTS_PATH=./data/video-projects.json MEDIA_ASSETS_ROOT=./data/media-assets RENDER_OUTPUTS_ROOT=./data/render-outputs SAQLAIN_ACTOR_ID=user:saqlain python -m src.tasks.mcp_server

All three paths are optional; defaults are files under the repository's data directory. The process waits for MCP protocol messages on stdin/stdout. Do not type commands into its terminal after it starts. Logs must go to stderr, not stdout.

## Hermes configuration example

Add this under `mcp_servers` in `~/.hermes/config.yaml`. Replace the path with the absolute path to this repository on the machine running Hermes:

    mcp_servers:
      saqlain_workspace:
        command: "python"
        args:
          - "-m"
          - "src.tasks.mcp_server"
        env:
          TASK_STORE_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/tasks.json"
          AGENT_REGISTRY_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/agents.json"
          APPROVAL_STORE_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/approvals.json"
          SAQLAIN_ACTOR_ID: "user:saqlain"
          MEMORY_STORE_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/memory.json"
          WORKSPACE_FILES_ROOT: "/absolute/path/to/saqlain-ai-cloud-os/data/workspace-files"
          BROWSER_ALLOWED_DOMAINS: "example.com,docs.example.com"
          CODING_WORKSPACE_ROOT: "/absolute/path/to/project"
          VIDEO_PROJECTS_PATH: "/absolute/path/to/saqlain-ai-cloud-os/data/video-projects.json"
          MEDIA_ASSETS_ROOT: "/absolute/path/to/saqlain-ai-cloud-os/data/media-assets"
          RENDER_OUTPUTS_ROOT: "/absolute/path/to/saqlain-ai-cloud-os/data/render-outputs"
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
            - enqueue_assigned_workspace_task
            - list_workspace_jobs
            - list_workspace_agents
            - create_approval_request
            - list_pending_approval_requests
            - save_workspace_memory
            - search_workspace_memory
            - list_workspace_memories
            - delete_workspace_memory
            - save_workspace_file
            - list_workspace_files
            - read_workspace_file
            - delete_workspace_file
            - browser_navigate
            - browser_read_page
            - browser_click
            - browser_fill
            - inspect_project_file
            - propose_project_edit
            - create_video_project
            - list_video_projects
            - get_video_project
            - queue_video_render
            - list_render_outputs
            - list_multimodal_providers
            - analyze_image_asset
            - transcribe_audio_asset
            - understand_audio_asset
            - analyze_video_asset
            - create_voice_profile
            - list_voice_profiles
            - delete_voice_profile
            - update_video_project
            - upload_media_asset
            - list_media_assets
            - read_media_asset
            - delete_media_asset
          resources: false
          prompts: false

Hermes `trust: untrusted` is intentional: write-capable MCP calls should require the normal user approval surface. Tool annotations are behavioural hints, not a substitute for authorization.

## Verify in Hermes

After installing the dependency and restarting Hermes, inspect its MCP tools/status and confirm all forty-two tools are registered. Test list operations, create a dummy task and approval request, then inspect them. Approval decisions must remain outside model-callable MCP tools; the authenticated REST API remains the human decision surface.

## Creating and using multiple narration voices

1. Upload a clean voice sample with `upload_media_asset` (audio MIME type).
2. Create a reusable profile with `create_voice_profile`, including the exact words spoken in the reference sample and an optional language/style hint.
3. Use the returned profile UUID as the scene's `voice_profile` when calling `create_video_project` or `update_video_project`.
4. The private render worker resolves that profile through `VOICE_LIBRARY_PATH`, reads its owner-scoped reference audio, and sends it only to the enabled local MOSS-TTS server.

The reference sample is never made public. A profile cannot be deleted while an owned storyboard scene references it. After the profile is no longer used, deleting it retains the audio asset; the audio asset deletion tool refuses to delete samples still referenced by a profile.

## Data and runtime caveats

- The MCP server and Hermes must run on the same machine for this stdio example. Each tenant must have a separately configured MCP process and separate storage paths if data-at-rest separation is required.
- The JSON files and SQLite database must be on persistent storage if records must survive restarts. Memory notes are explicit workspace records, not automatic conversation memory or semantic/vector retrieval; search currently uses bounded substring matching. Workspace file storage accepts only bounded UTF-8 text files with .txt, .md, .json, .csv or .log extensions. It uses generated opaque IDs and per-owner directories; callers cannot provide filesystem paths. Treat the configured storage root as private trusted data and back it up.
- Agent states are records, not live health checks. Never label an agent online without an actual successful probe.
- Multimodal model adapters are opt-in through `SAQLAIN_OMNI_ENABLED`, `SAQLAIN_VISION_ENABLED`, `SAQLAIN_ASR_ENABLED` and `SAQLAIN_TTS_ENABLED`; they accept only literal loopback HTTP endpoints, disable proxy use and reject redirects. Qwen3-Omni handles mixed image/audio/video understanding, Qwen3-VL handles image-only requests, and Qwen3-ASR handles transcription. If a capability has no enabled local provider, its MCP tool returns a clear unavailable error. No model weights or inference server are bundled.
- Media assets are stored privately under `MEDIA_ASSETS_ROOT`, separated by owner and addressed by opaque UUIDs. The MCP base64 upload accepts up to 5 MB per asset; use the authenticated raw streaming `POST /media/assets` workspace API for larger files (see [MEDIA_UPLOADS.md](MEDIA_UPLOADS.md)). Both paths check the supported MIME allowlist and file signatures and record SHA-256 digests. The supported types are JPEG, PNG, WebP, GIF, MP3, WAV, OGG, M4A, MP4 and WebM. Asset reads verify size and digest; asset metadata is never a public URL. The MCP read tool returns base64 and therefore should only be used for bounded assets. This is local filesystem storage, not object storage/CDN, and it has no malware scanning or media transcoding. Storyboard asset references are checked against the current actor's asset inventory.\n- MOSS-TTS-Local-Transformer-v1.5 is available through a separate local speech adapter and an FFmpeg storyboard narration wrapper. The wrapper resolves named scene voices from the persistent `VOICE_LIBRARY_PATH` store; each profile points to an owned reference audio asset and transcript. The worker host must explicitly enable the model and inject the wrapper into `FFmpegRenderer`; non-default speech speed is not yet supported by that wrapper.
- Video project tools store storyboard metadata only. Each project has a title, aspect ratio (9:16, 16:9, 1:1 or 4:5), up to 100 scenes, narration, visual prompts, bounded durations and optional opaque asset IDs. Records are owner-scoped in `VIDEO_PROJECTS_PATH`. The `queue_video_render` tool validates project ownership and render budgets, then adds a job using the reserved `video-renderer` agent ID. `queue_storyboard_scene_image_generation` queues ComfyUI image generation for one owned scene when `SAQLAIN_IMAGE_ENABLED=1`; it never accepts a workflow JSON or URL from the caller. `list_render_outputs` returns metadata only, never raw video bytes. The trusted worker factory injects reserved media adapters and filters queue claims to only its adapter IDs; no ComfyUI server, model weights or FFmpeg runtime is installed automatically. The production integration still needs a trusted worker runtime and renderer with CPU/memory/time/output limits; Telegram Serverless compatibility remains unverified.\n- Coding MCP tools fail closed with `coding_workspace_unavailable` until the trusted host calls `configure_coding_workspace(root)` with an existing project directory. Inspection is limited to selected source/config/document extensions and bounded file sizes. Paths are project-relative; traversal, symlinks, secret/data/dependency directories and unsupported file types are rejected. `propose_project_edit` returns a unified diff only and never writes the file. There is no shell execution, test execution, package installation, automatic patch application or coding model connected. A future apply operation must be mediated by an authenticated human approval workflow and an isolated execution environment.\n- Browser MCP tools fail closed with `browser_runtime_unavailable` until a trusted host injects an implementation using `configure_browser_adapter(adapter)`. This repository currently provides the controller and policy, not a bundled Playwright/browser process. HTTPS-only URL checks reject credentials, nonstandard ports, localhost and non-public resolved IPs; an optional `BROWSER_ALLOWED_DOMAINS` restricts hostnames. Redirects/current URLs are revalidated after navigation and clicks. DNS checks alone do not prevent DNS rebinding or guarantee browser-process network isolation: the eventual browser runtime must enforce egress restrictions, revalidate every redirect/request, and run sandboxed. Form submission, downloads, arbitrary file access and shell execution are not exposed.
- An approval record is not execution. Approval does not launch the action.
- This is not a remote MCP endpoint and does not work by itself on Telegram Serverless.
- The browser dashboard still uses localStorage and is not connected to this MCP server or the REST API.
- Do not expose a bearer token in the browser. A future remote deployment needs a separately designed authenticated HTTP MCP transport and user identity model.
- No Hermes binary or local model server is installed or started automatically. The repository includes an adapter that can launch an already-installed Hermes CLI when the dedicated worker is explicitly enabled and configured.
