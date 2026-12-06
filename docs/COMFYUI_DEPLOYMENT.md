# Local ComfyUI + FLUX storyboard image generation

This guide configures the optional image-generation worker in Saqlain AI Cloud OS. It uses a separate ComfyUI process and a deployment-owned API workflow. The application does not download model weights, install custom nodes, or expose ComfyUI to the public internet.

## 1. Runtime topology

- Android/Telegram/dashboard: submits a storyboard scene prompt and checks the queued job.
- Saqlain API/MCP process: authenticates the user, verifies project ownership, and enqueues a job.
- Persistent worker: claims only its injected media adapter jobs, sends the prompt to ComfyUI, stores the returned image in the user's private media store, and attaches its opaque asset ID to the scene.
- ComfyUI: runs on a compatible GPU host and serves HTTP on loopback only.

The FLUX.1-schnell weights are Apache-2.0. ComfyUI is GPL-3.0 and runs as a separate process; it is not vendored into this repository. Review custom-node licenses and source code before installing them.

## 2. Install ComfyUI and model files

Install ComfyUI in a separate Python environment using its official installation instructions. Install the FLUX.1-schnell checkpoint files exactly as described by the official ComfyUI/FLUX workflow documentation. Do not put model weights inside this application repository.

Use only the custom nodes needed by the workflow, and review/pin them. A ComfyUI workflow can execute arbitrary custom-node code, so the workflow file and ComfyUI installation are trusted deployment configuration, not user uploads.

Start ComfyUI bound to loopback:

```sh
python main.py --listen 127.0.0.1 --port 8188
```

Do not bind to `0.0.0.0`, publish port 8188, or expose the ComfyUI API to Telegram clients. If ComfyUI runs on a separate GPU host, keep its listener on that host's loopback and use a private authenticated tunnel from the worker, for example an SSH local forward that exposes the remote loopback service only to the worker's own loopback interface. The application adapter intentionally rejects non-loopback URLs.

## 3. Export a trusted API workflow

1. Open the ComfyUI web UI on the trusted worker/GPU network.
2. Build and test a FLUX.1-schnell image workflow using the installed model files.
3. Ensure the workflow includes a positive text-conditioning node. Configure its node ID and input name.
4. Optionally include a negative text-conditioning node.
5. Optionally include a latent/image-size node with width and height inputs.
6. Optionally include a sampler/noise node with a seed input. If you want deterministic seeds passed from the workspace, this node mapping is required.
7. Ensure the workflow writes a final image to ComfyUI's output folder.
8. Export/save the workflow in **API format** (the node-ID JSON prompt graph), not the normal UI workflow format.
9. Store the JSON file at an absolute path readable by the worker service account, outside user-upload directories.

The adapter never accepts a workflow graph or node IDs from Telegram/MCP. It loads this trusted file once when the worker starts and only changes the configured text, dimensions and optional seed inputs per job.

## 4. Configure the worker

Copy the relevant variables from `.env.example` into the worker's protected environment. Example:

```sh
export SAQLAIN_DATA_DIR=/var/lib/saqlain-ai-cloud-os
export SAQLAIN_WORKER_FACTORY=src.deployment.video_worker:build_supervisor
export SAQLAIN_IMAGE_ENABLED=1
export SAQLAIN_IMAGE_BASE_URL=http://127.0.0.1:8188
export SAQLAIN_IMAGE_MODEL_ID=black-forest-labs/FLUX.1-schnell
export SAQLAIN_IMAGE_WORKFLOW_PATH=/etc/saqlain/comfyui-flux-api.json

# Replace these example IDs with IDs from your exported API workflow.
export SAQLAIN_IMAGE_PROMPT_NODE_ID=6
export SAQLAIN_IMAGE_PROMPT_INPUT=text
export SAQLAIN_IMAGE_NEGATIVE_NODE_ID=7
export SAQLAIN_IMAGE_NEGATIVE_INPUT=text
export SAQLAIN_IMAGE_SIZE_NODE_ID=5
export SAQLAIN_IMAGE_WIDTH_INPUT=width
export SAQLAIN_IMAGE_HEIGHT_INPUT=height
export SAQLAIN_IMAGE_SEED_NODE_ID=3
export SAQLAIN_IMAGE_SEED_INPUT=seed

export SAQLAIN_IMAGE_TIMEOUT_SECONDS=900
export SAQLAIN_IMAGE_POLL_SECONDS=1
python -m src.jobs.runner
```

The node IDs above are placeholders only. Use the actual IDs and input names from your workflow. If the workflow has no negative-prompt or size node, leave the corresponding node ID blank; the default aspect-ratio dimensions will then not be applied to the workflow. If it has no seed node, leave `SAQLAIN_IMAGE_SEED_NODE_ID` blank and do not pass a seed from MCP.

The model ID is descriptive metadata; the model actually loaded is determined by your ComfyUI workflow. The API-format workflow must already reference the FLUX.1-schnell files installed on that ComfyUI host.

## 5. Keep API and worker storage paths identical

The API/MCP process and worker must share the same absolute values for:

- `SAQLAIN_DATA_DIR`
- `JOB_QUEUE_PATH`
- `VIDEO_PROJECTS_PATH`
- `MEDIA_ASSETS_ROOT`
- `RENDER_OUTPUTS_ROOT`
- `VOICE_LIBRARY_PATH`

If a variable is not overridden, the reference worker factory places its files under `SAQLAIN_DATA_DIR`. The MCP server uses the same data root. The worker directory is restricted to the service account on POSIX systems.

The current media store has a 5 MB per-image limit. ComfyUI outputs larger than that are rejected rather than silently truncated. Reverse proxies, process managers, disk quotas and GPU memory remain separate deployment limits.

## 6. Queue a scene image

1. Create or open a storyboard project.
2. Save a visual prompt for the target scene.
3. Ask the connected Hermes agent to call `queue_storyboard_scene_image_generation` with the project ID and one-based scene number, or use the authenticated workspace API once its dashboard control is enabled.
4. The MCP/API request returns a queued job ID; it does not wait for GPU generation.
5. The worker polls ComfyUI with queue heartbeats. On success, it stores the image privately and atomically puts the new asset ID first in the selected scene's asset list.
6. Queue the video render after the image job is completed.

The worker only claims jobs for adapters it has explicitly injected. Enabling image generation adds the reserved `storyboard-image-generator` adapter; unrelated coding, research and browser jobs remain queued for their own workers.

## 7. Troubleshooting

- **Workflow rejected:** verify the file is API-format JSON and all configured node IDs/input names exist.
- **No image output:** verify the workflow reaches a Save Image/output node and writes to the output folder.
- **Unsafe output path:** a custom node returned a filename/subfolder containing path traversal or an unsupported path; fix the workflow/custom node rather than weakening validation.
- **Image too large:** lower the workflow output dimensions or use a reviewed compression/save node. Do not raise the asset limit without reviewing disk quotas and API/proxy limits.
- **Worker never claims image jobs:** confirm `SAQLAIN_IMAGE_ENABLED=1`, a valid workflow path, a prompt node ID, and that the worker was restarted after changing environment variables.
- **ComfyUI unreachable:** verify it listens on 127.0.0.1:8188 from the worker's network namespace. The adapter disables environment proxies and refuses remote hostnames/IPs by design.

## Official references

- [ComfyUI installation and repository](https://github.com/Comfy-Org/ComfyUI)
- [ComfyUI server HTTP routes](https://github.com/Comfy-Org/docs/blob/main/development/comfyui-server/comms_routes.mdx)
- [Black Forest Labs FLUX.1-schnell model card](https://huggingface.co/black-forest-labs/FLUX.1-schnell)
