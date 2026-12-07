"""Static checks for the optional GitHub Codespaces runtime profile."""
from __future__ import annotations

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CodespacesWorkspaceTests(unittest.TestCase):
    def test_devcontainer_config_is_valid_and_forwards_expected_ports(self):
        config = json.loads((ROOT / ".devcontainer" / "devcontainer.json").read_text())
        docker_feature = next((name for name in config["features"] if name.startswith("ghcr.io/devcontainers/features/docker-in-docker:")), None)
        self.assertIsNotNone(docker_feature)
        self.assertIn(docker_feature.rsplit(":", 1)[1], {"4", "4.1.3"})
        self.assertEqual(config["features"][docker_feature]["dockerDashComposeVersion"], "v2")
        self.assertEqual(config["postStartCommand"], "bash .devcontainer/launch.sh")
        self.assertEqual(config["build"]["dockerfile"], "Dockerfile")
        dockerfile = (ROOT / ".devcontainer" / "Dockerfile").read_text()
        self.assertIn("FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm", dockerfile)
        self.assertIn("dl.yarnpkg.com", dockerfile)
        self.assertNotIn("ghcr.io/devcontainers/features/python:1", config["features"])
        self.assertEqual(config["forwardPorts"], [8000, 8001])
        self.assertEqual(config["portsAttributes"]["8000"]["visibility"], "private")
        self.assertEqual(config["portsAttributes"]["8001"]["visibility"], "public")
        self.assertIn("workspaces/", (ROOT / ".gitignore").read_text())
        self.assertIn("chmod 0777 workspaces workspaces/default", (ROOT / ".devcontainer" / "setup.sh").read_text())

    def test_codespaces_startup_is_nonblocking_and_waits_for_docker(self):
        launcher = (ROOT / ".devcontainer" / "launch.sh").read_text()
        supervisor = (ROOT / ".devcontainer" / "startup-supervisor.sh").read_text()
        self.assertIn("nohup bash .devcontainer/startup-supervisor.sh", launcher)
        self.assertNotIn("codespaces-start.pid", launcher)
        self.assertIn("flock -n 9", supervisor)
        self.assertIn("docker info", supervisor)
        self.assertIn("seq 1 180", supervisor)
        self.assertIn("sleep 5", supervisor)
        self.assertIn("exec bash .devcontainer/start.sh", supervisor)

    def test_startup_runs_core_and_unified_worker_together(self):
        script = (ROOT / ".devcontainer" / "start.sh").read_text()
        self.assertIn("docker compose up -d --build api", script)
        self.assertIn("docker compose --profile agent-worker --profile local-model build agent-worker", script)
        self.assertIn("docker compose --profile agent-worker --profile local-model up -d agent-worker", script)
        self.assertIn('available_kb="$(df -Pk / | awk \'NR == 2 { print $4 }\')"', script)
        self.assertIn("docker builder prune -af --filter until=24h", script)
        self.assertIn("docker image prune -f", script)
        self.assertIn("Less than 2 GiB remains after safe cleanup", script)
        self.assertIn("docker inspect --format '{{.State.Health.Status}}'", script)
        self.assertIn("MausBot agent worker is healthy.", script)
        self.assertIn("Unsupported agent flags are enabled", script)
        self.assertIn("docker compose --profile local-model up -d llama", script)
        self.assertIn("SAQLAIN_LOCAL_MODEL_ENABLED", script)
        self.assertIn("MAUSBOT_HERMES_ENABLED", script)
        self.assertIn("MAUSBOT_AIDER_ENABLED", script)
        self.assertIn("MAUSBOT_OPENCLAW_ENABLED", script)
        self.assertIn("MAUSBOT_OPENCODE_ENABLED", script)
        self.assertIn("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", script)
        self.assertIn("MAUSBOT_OPENCLAW_API_TOKEN", (ROOT / ".devcontainer" / "setup.sh").read_text())
        self.assertIn("OPENHANDS|MCP_AGENT", script)
        self.assertIn('|| [[ "$aider_enabled" == "yes" ]]; }; then', script)
        self.assertIn('|| "$aider_enabled" == "yes" ]]; then', script)
        self.assertIn('aider_enabled="$(read_flag MAUSBOT_AIDER_ENABLED)"', script)
        self.assertIn('[[ "$aider_enabled" == "yes" ]]', script)
        self.assertIn("docker compose up -d telegram", script)
        self.assertIn("register_webhook", script)
        self.assertIn("TELEGRAM_ALLOWED_USER_IDS", script)

    def test_setup_generates_local_secrets_without_printing_them(self):
        script = (ROOT / ".devcontainer" / "setup.sh").read_text()
        self.assertIn("secrets.token_urlsafe", script)
        self.assertIn("SAQLAIN_LOCAL_MODEL_ENABLED", script)
        self.assertIn("MAUSBOT_HERMES_ENABLED", script)
        self.assertIn('"MAUSBOT_AIDER_ENABLED": "1"', script)
        self.assertIn('"MAUSBOT_AIDER_MODEL": "Qwen/Qwen3-4B-GGUF:Q4_K_M"', script)
        self.assertIn("MAUSBOT_OPENCLAW_API_TOKEN", script)
        self.assertIn("MAUSBOT_OPENCODE_PASSWORD", script)
        self.assertIn("MAUSBOT_OPENCODE_ENABLED", script)
        self.assertIn("path.chmod(0o600)", script)
        self.assertNotIn("print(api_token)", script)
        self.assertNotIn("print(webhook_secret)", script)

    def test_localai_profile_is_private_optional_and_persistent(self):
        compose = (ROOT / "compose.yaml").read_text()
        service = compose.split("  localai:\n", 1)[1].split("  # The reviewed Codespaces worker image", 1)[0]
        self.assertIn('profiles: ["localai"]', service)
        self.assertIn("image: localai/localai:v5.0.0", service)
        self.assertIn('LOCALAI_MAX_CONCURRENT_BACKEND_REQUESTS: "1"', service)
        self.assertIn('LOCALAI_MAX_ACTIVE_BACKENDS: "1"', service)
        self.assertIn("localai-models:/models", service)
        self.assertIn("localai-backends:/backends", service)
        self.assertIn("localai-configuration:/configuration", service)
        self.assertIn("localai-data:/data", service)
        self.assertNotIn("ports:", service)
        self.assertIn("/readyz", service)
        docs = (ROOT / "docs" / "FREE_CLOUD_WORKSPACE.md").read_text()
        self.assertIn("LocalAI multimodal runtime", docs)
        self.assertIn("LocalAI has no published host port", docs)

    def test_video_worker_profile_is_optional_and_uses_an_environment_allowlist(self):
        compose = (ROOT / "compose.yaml").read_text()
        service = compose.split("  video-worker:\n", 1)[1].split("  # The reviewed Codespaces worker image", 1)[0]
        self.assertIn('profiles: ["video-worker"]', service)
        self.assertIn("src.deployment.video_worker:build_supervisor", service)
        self.assertIn("app-data:/var/lib/saqlain-ai-cloud-os", service)
        self.assertIn("SAQLAIN_IMAGE_ENABLED:", service)
        self.assertIn("SAQLAIN_TTS_ENABLED:", service)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", service)
        self.assertNotIn("TELEGRAM_WEBHOOK_SECRET", service)
        self.assertNotIn("SAQLAIN_API_TOKEN", service)

    def test_docs_disclose_ephemeral_quota_and_agent_gates(self):
        docs = (ROOT / "docs" / "FREE_CLOUD_WORKSPACE.md").read_text()
        self.assertIn("not a permanent server", docs)
        self.assertIn("not a 24/7 always-on bot", docs)
        self.assertIn("maximum lifetime of 12 hours", docs)
        self.assertIn("120 Codespaces core-hours", docs)
        self.assertIn("Qwen3-4B", docs)
        self.assertIn("OpenClaw Gateway", docs)
        worker_script = (ROOT / "scripts" / "start-agent-worker.sh").read_text()
        self.assertIn("touch /tmp/agent-worker-ready", worker_script)
        self.assertIn("openclaw gateway --port 18789", worker_script)
        self.assertIn("opencode serve", worker_script)
        self.assertIn("--hostname 127.0.0.1 --port 4096", worker_script)
        self.assertIn("gateway.bind loopback", worker_script)
        self.assertIn("Aider CLI v0.86.0", docs)
        worker_image = (ROOT / "Dockerfile.worker").read_text()
        self.assertIn("aider-chat==0.86.0", worker_image)
        self.assertIn("/app/.venvs/aider/bin/aider --version", worker_image)
        self.assertIn("OpenHands and generic MCP agent runtimes are not bundled", docs)
        worker_script = (ROOT / "scripts" / "start-agent-worker.sh").read_text()
        self.assertIn("aider --version", worker_script)
        self.assertIn("git -C \"$MAUSBOT_AIDER_WORKSPACE_DIR\" init -q", worker_script)


if __name__ == "__main__":
    unittest.main()
