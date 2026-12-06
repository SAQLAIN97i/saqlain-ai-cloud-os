import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.mausbot.control import MausBotCoordinator, MausBotRegistry
from src.tasks.store import TaskStore
from src.telegram.mausbot_handler import MausBotTelegramHandler
from src.video.assets import MediaAssetStore


class FakeResponse:
    def __init__(self, data, headers=None):
        self.stream = io.BytesIO(data)
        self.headers = headers or {}

    def read(self, size=-1):
        return self.stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()


class FakePerception:
    def analyze_image(self, owner, asset_id, prompt, allow_remote=False):
        return type("Result", (), {
            "provider_id": "local-vision", "model_id": "qwen-vl",
            "text": "The image shows a cat.", "transcript": None, "warnings": (),
        })()

    def analyze_audio(self, owner, asset_id, prompt, transcribe=True, allow_remote=False):
        return type("Result", (), {
            "provider_id": "local-asr", "model_id": "qwen-asr",
            "text": "A person says hello.", "transcript": "Hello there.", "warnings": (),
        })()

    def analyze_video(self, owner, asset_id, prompt, allow_remote=False):
        return type("Result", (), {
            "provider_id": "local-omni", "model_id": "qwen-omni",
            "text": "A person walks through a room.", "transcript": None, "warnings": (),
        })()


class TelegramMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.assets = MediaAssetStore(root / "media")
        self.responses = []
        self.calls = []

        def http_open(request, timeout=None):
            self.calls.append(request.full_url)
            if "/getFile?" in request.full_url:
                return FakeResponse(json.dumps({
                    "ok": True,
                    "result": {"file_path": "photos/test-media.jpg", "file_size": len(self.media_bytes)},
                }).encode())
            return FakeResponse(self.media_bytes, {"Content-Length": str(len(self.media_bytes))})

        self.http_open = http_open
        self.handler = MausBotTelegramHandler(
            MausBotCoordinator(MausBotRegistry(root / "registry.json")),
            MausBotRegistry(root / "registry2.json"),
            TaskStore(root / "tasks.json"),
            AgentRegistry(root / "agents.json"),
            SQLiteJobQueue(root / "jobs.sqlite3"),
            ApprovalStore(root / "approvals.json"),
            {12345: "user:alice"},
            bot_token="123:bot-token", media_assets=self.assets,
            perception_service=FakePerception(), http_open=http_open,
            max_media_bytes=1_000_000,
        )

    def tearDown(self):
        self.temp.cleanup()

    def update(self, media_key, media, caption=None):
        message = {
            "from": {"id": 12345},
            "chat": {"id": 999, "type": "private"},
            media_key: media,
        }
        if caption:
            message["caption"] = caption
        return {"message": message}

    def test_photo_downloads_to_private_store_and_runs_vision(self):
        self.media_bytes = b"\xff\xd8\xff" + b"jpeg-image-content"
        update = self.update("photo", [{"file_id": "photo-file-1", "file_size": len(self.media_bytes)}], "What is in this photo?")
        reply = self.handler.handle_update(update)
        self.assertIn("The image shows a cat.", reply["text"])
        rows = self.assets.list_assets("user:alice")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mime_type"], "image/jpeg")
        self.assertEqual(len(self.calls), 2)
        self.assertIn("api.telegram.org", self.calls[0])

    def test_voice_note_runs_local_asr_and_returns_transcript(self):
        self.media_bytes = b"OggS" + b"voice-audio"
        reply = self.handler.handle_update(self.update(
            "voice", {"file_id": "voice-file-1", "file_size": len(self.media_bytes)},
        ))
        self.assertIn("Hello there.", reply["text"])
        self.assertIn("local-asr", reply["text"])

    def test_video_runs_local_omni_analysis(self):
        self.media_bytes = b"\x00\x00\x00\x18ftypmp42" + b"video-data"
        reply = self.handler.handle_update(self.update(
            "video", {"file_id": "video-file-1", "file_size": len(self.media_bytes), "mime_type": "video/mp4"},
        ))
        self.assertIn("A person walks through a room.", reply["text"])
        self.assertIn("local-omni", reply["text"])

    def test_rejects_oversized_file_before_download(self):
        reply = self.handler.handle_update(self.update(
            "video", {"file_id": "large-file", "file_size": 2_000_000, "mime_type": "video/mp4"},
        ))
        self.assertIn("upload limit", reply["text"])
        self.assertEqual(self.calls, [])

    def test_background_media_returns_immediately_and_sends_followup(self):
        self.media_bytes = b"\xff\xd8\xff" + b"jpeg-image-content"
        completed = threading.Event()
        sent = []

        def background_open(request, timeout=None):
            if "/getFile?" in request.full_url:
                return FakeResponse(json.dumps({
                    "ok": True, "result": {"file_path": "photos/background.jpg", "file_size": len(self.media_bytes)},
                }).encode())
            if "/file/bot" in request.full_url:
                return FakeResponse(self.media_bytes, {"Content-Length": str(len(self.media_bytes))})
            payload = json.loads(request.data.decode("utf-8"))
            sent.append(payload)
            if "The image shows a cat." in payload["text"]:
                completed.set()
            return FakeResponse(b'{"ok":true}')

        self.handler.http_open = background_open
        self.handler.media_background = True
        reply = self.handler.handle_update(self.update(
            "photo", [{"file_id": "background-photo", "file_size": len(self.media_bytes)}],
        ))
        self.assertIsNone(reply)
        self.assertTrue(completed.wait(5))
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["chat_id"], 999)
        self.assertIn("Analysis is starting", sent[0]["text"])
        self.assertIn("The image shows a cat.", sent[1]["text"])

    def test_rejects_unsafe_telegram_file_path(self):
        self.media_bytes = b"\xff\xd8\xff" + b"jpeg"
        def unsafe_open(request, timeout=None):
            self.calls.append(request.full_url)
            return FakeResponse(json.dumps({
                "ok": True, "result": {"file_path": "../private/secret.jpg", "file_size": 7},
            }).encode())
        self.handler.http_open = unsafe_open
        reply = self.handler.handle_update(self.update(
            "photo", [{"file_id": "photo-file-1", "file_size": 7}],
        ))
        self.assertIn("unsafe media path", reply["text"])
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
