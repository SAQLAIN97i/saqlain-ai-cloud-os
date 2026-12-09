"""Static security regression checks for the Docker Compose agent worker."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ComposeWorkerEnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        marker = "  agent-worker:\n"
        if marker not in cls.compose:
            raise AssertionError("agent-worker service is missing")
        cls.worker = cls.compose.split(marker, 1)[1].split("\nvolumes:\n", 1)[0]

    def test_worker_does_not_inherit_the_full_env_file(self):
        self.assertNotIn("env_file:", self.worker)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", self.worker)
        self.assertNotIn("TELEGRAM_WEBHOOK_SECRET", self.worker)
        self.assertNotIn("SAQLAIN_API_TOKEN", self.worker)
        self.assertNotIn("SAQLAIN_API_CREDENTIALS_JSON", self.worker)


    def test_api_telegram_and_caddy_receive_separate_environment_allowlists(self):
        api = self.compose.split("  api:\n", 1)[1].split("  telegram:\n", 1)[0]
        telegram = self.compose.split("  telegram:\n", 1)[1].split("  # Optional public HTTPS ingress", 1)[0]
        caddy = self.compose.split("  caddy:\n", 1)[1].split("  # CPU-only local text model", 1)[0]
        self.assertNotIn("env_file:", api)
        self.assertIn("SAQLAIN_API_TOKEN:", api)
        self.assertIn("SAQLAIN_API_CREDENTIALS_JSON:", api)
        self.assertIn("next(iter", api)
        self.assertIn("LOCALAI_API_KEY:", api)
        self.assertNotIn("TELEGRAM_BOT_TOKEN:", api)
        self.assertNotIn("env_file:", telegram)
        self.assertIn("TELEGRAM_BOT_TOKEN:", telegram)
        self.assertIn("LOCALAI_API_KEY:", telegram)
        self.assertNotIn("SAQLAIN_API_TOKEN:", telegram)
        self.assertNotIn("MAUSBOT_OPENCODE_PASSWORD:", telegram)
        self.assertNotIn("env_file:", caddy)
        self.assertIn("DOMAIN:", caddy)
        self.assertIn("ACME_EMAIL:", caddy)
        self.assertNotIn("LOCALAI_API_KEY:", caddy)

    def test_worker_uses_reviewed_multi_agent_image_and_persistent_home(self):
        self.assertIn("dockerfile: Dockerfile.worker", self.worker)
        self.assertIn("hermes-data:/app/.hermes", self.worker)
        self.assertIn("openclaw-data:/app/.openclaw", self.worker)
        self.assertIn("opencode-config:/app/.config/opencode", self.worker)
        self.assertIn("opencode-data:/app/.local/share/opencode", self.worker)\n        self.assertIn("ecc-data:/app/.local/share/ecc-source", self.worker)\n        dockerfile = (ROOT / "Dockerfile.worker").read_text(encoding="utf-8")\n        self.assertIn("/app/.local/share/ecc-source", dockerfile)
        self.assertIn("MAUSBOT_OPENCODE_PASSWORD:", self.worker)
        self.assertIn("MAUSBOT_ECC_ENABLED:", self.worker)
        self.assertIn("MAUSBOT_ECC_REF:", self.worker)\n        self.assertIn("MAUSBOT_ECC_FORCE:", self.worker)
        self.assertIn("ecc-data:/app/.local/share/ecc-source", self.worker)
        self.assertIn("scripts/start-agent-worker.sh", self.worker)
        installer = (ROOT / "scripts/install-ecc-adapters.sh").read_text(encoding="utf-8")
        self.assertIn("--target hermes", installer)
        self.assertIn("--target opencode", installer)
        self.assertIn("MAUSBOT_ECC_REF", installer)
        self.assertIn("npm run build:opencode", installer)
        worker_start = (ROOT / "scripts/start-agent-worker.sh").read_text(encoding="utf-8")
        self.assertIn("Existing OpenCode config is invalid; refusing to overwrite it.", worker_start)
        self.assertIn("merged[key] = {**merged[key], **value}", worker_start)
        self.assertIn('test: ["CMD-SHELL", "test -f /tmp/agent-worker-ready"]', self.worker)
        self.assertIn("start_period: 600s", self.worker)

    def test_worker_image_pins_opencode_openclaw_and_hermes_runtimes(self):
        dockerfile = (ROOT / "Dockerfile.worker").read_text(encoding="utf-8")
        self.assertIn("node:26.14.0-bookworm-slim", dockerfile)
        self.assertIn("npm@12.2.3", dockerfile)
        self.assertIn("openclaw@2026.12.3", dockerfile)
        self.assertIn("@opencode/cli@2.4.5", dockerfile)
        self.assertIn("opencode --version", dockerfile)
        self.assertIn("hermes --version", dockerfile)

    def test_worker_receives_only_explicit_runtime_configuration(self):
        self.assertIn("SAQLAIN_WORKER_FACTORY:", self.worker)
        self.assertIn("SAQLAIN_ACTOR_ID:", self.worker)
        self.assertIn("MAUSBOT_OPENCODE_ENABLED:", self.worker)
        self.assertIn("MAUSBOT_OPENCODE_PASSWORD:", self.worker)
        self.assertIn("MAUSBOT_HERMES_ENABLED:", self.worker)
        self.assertIn("MAUSBOT_OPENCLAW_ENABLED:", self.worker)
        self.assertIn("MAUSBOT_OPENCLAW_API_TOKEN:", self.worker)
        self.assertIn("MAUSBOT_OPENCLAW_WORKSPACE_DIR:", self.worker)
        self.assertIn("MAUSBOT_MCP_AGENT_ENABLED:", self.worker)
        self.assertNotIn("TELEGRAM_BOT_TOKEN:", self.worker)
        self.assertNotIn("SAQLAIN_API_TOKEN:", self.worker)
        self.assertNotIn("LOCALAI_API_KEY:", self.worker)


if __name__ == "__main__":
    unittest.main()
