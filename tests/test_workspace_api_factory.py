import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from src.deployment.workspace_api import build_application
from src.video.assets import MediaAssetStore


def request(app, method, path, token, payload=None):
    body = b"" if payload is None else json.dumps(payload).encode()
    environ = {}
    setup_testing_defaults(environ)
    environ.update({
        "REQUEST_METHOD": method, "PATH_INFO": path,
        "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
        "HTTP_AUTHORIZATION": "Bearer " + token, "wsgi.input": io.BytesIO(body),
    })
    captured = {}
    raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
    return captured["status"], json.loads(raw.decode())


class WorkspaceApiFactoryTests(unittest.TestCase):
    def test_single_actor_factory_shares_persistent_voice_and_media_stores(self):
        with tempfile.TemporaryDirectory() as temp:
            token = "a" * 48
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_TOKEN": token,
                "SAQLAIN_ACTOR_ID": "owner:saqlain",
            })
            status, created = request(app, "POST", "/video/voices/profiles", token, {
                "name": "Narrator", "filename": "voice.wav", "mime_type": "audio/wav",
                "content_base64": base64.b64encode(b"RIFF0000WAVEvoice").decode(),
                "reference_transcript": "A short reference transcript.", "language": "hi-IN",
            })
            self.assertTrue(status.startswith("201"))
            profile_id = created["profile"]["id"]
            self.assertTrue((Path(temp) / "voice-library.json").exists())
            self.assertTrue((Path(temp) / "media-assets" / "index.json").exists())
            status, listed = request(app, "GET", "/video/voices/profiles", token)
            self.assertTrue(status.startswith("200"))
            self.assertEqual(listed["profiles"][0]["id"], profile_id)

    def test_multiple_actor_tokens_are_mapped_to_distinct_private_owners(self):
        with tempfile.TemporaryDirectory() as temp:
            token_a, token_b = "A" * 48, "B" * 48
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_CREDENTIALS_JSON": json.dumps({
                    token_a: {"actor_id": "owner:a", "role": "admin"},
                    token_b: {"actor_id": "owner:b", "role": "user"},
                }),
            })
            status, created = request(app, "POST", "/video/voices/profiles", token_a, {
                "name": "Private", "filename": "private.wav", "mime_type": "audio/wav",
                "content_base64": base64.b64encode(b"RIFF0000WAVEprivate").decode(),
                "reference_transcript": "Private transcript",
            })
            self.assertTrue(status.startswith("201"))
            self.assertEqual(created["profile"]["source"], "moss")
            status, other = request(app, "GET", "/video/voices/profiles", token_b)
            self.assertTrue(status.startswith("200"))
            self.assertEqual(other["profiles"], [])
            status, denied = request(app, "GET", "/video/voices/profiles", "X" * 48)
            self.assertTrue(status.startswith("401"))

    def test_factory_injects_local_perception_but_keeps_models_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            token = "c" * 48
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_TOKEN": token,
                "SAQLAIN_ACTOR_ID": "owner:saqlain",
                "SAQLAIN_VISION_ENABLED": "0",
                "SAQLAIN_ASR_ENABLED": "0",
                "SAQLAIN_OMNI_ENABLED": "0",
            })
            assets = MediaAssetStore(Path(temp) / "media-assets")
            asset = assets.save_base64(
                "owner:saqlain", "photo.png", "image/png",
                base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode(),
            )
            status, providers = request(app, "GET", "/multimodal/providers", token)
            self.assertTrue(status.startswith("200"))
            self.assertEqual(providers["providers"], [])
            status, result = request(
                app, "POST", f"/media/assets/{asset['id']}/analyze", token, {},
            )
            self.assertTrue(status.startswith("503"))
            self.assertEqual(result["error"], "local_model_unavailable")
            self.assertIn("No configured provider", result["detail"])

    def test_factory_rejects_relative_data_and_store_paths(self):
        with self.assertRaises(ValueError):
            build_application({
                "SAQLAIN_DATA_DIR": "relative/data",
                "SAQLAIN_API_TOKEN": "a" * 48,
                "SAQLAIN_ACTOR_ID": "owner:a",
            })
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                build_application({
                    "SAQLAIN_DATA_DIR": temp,
                    "TASK_STORE_PATH": "relative/tasks.json",
                    "SAQLAIN_API_TOKEN": "a" * 48,
                    "SAQLAIN_ACTOR_ID": "owner:a",
                })

    def test_factory_requires_strong_bearer_token_and_actor(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                build_application({"SAQLAIN_DATA_DIR": temp, "SAQLAIN_API_TOKEN": "short", "SAQLAIN_ACTOR_ID": "owner:a"})
            with self.assertRaises(ValueError):
                build_application({"SAQLAIN_DATA_DIR": temp, "SAQLAIN_API_TOKEN": "a" * 48})

if __name__ == "__main__": unittest.main()
