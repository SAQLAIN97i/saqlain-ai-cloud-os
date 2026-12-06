import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from src.deployment.video_worker import build_supervisor
from src.video.render_queue import QueuedVideoRenderAdapter
from src.multimodal.image_generation import QueuedStoryboardImageAdapter

class VideoWorkerFactoryTests(unittest.TestCase):
    def test_factory_builds_persistent_video_only_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            env = {
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_WORKER_ID": "test-video-worker",
                "SAQLAIN_TTS_ENABLED": "0",
                "FFMPEG_BINARY": "ffmpeg",
            }
            with patch.dict(os.environ, env, clear=True):
                supervisor = build_supervisor()
            worker = supervisor.worker
            self.assertEqual(worker.worker_id, "test-video-worker")
            self.assertEqual(set(worker.adapters), {"video-renderer"})
            self.assertIsInstance(worker.adapters["video-renderer"], QueuedVideoRenderAdapter)
            self.assertIsNone(worker.adapters["video-renderer"].renderer.speech_synthesizer)
            self.assertEqual(Path(worker.queue.path).parent, Path(temp))
            self.assertIsNotNone(worker.tasks)


    def test_factory_injects_comfyui_image_adapter_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as temp:
            workflow = Path(temp) / "comfy-workflow.json"
            workflow.write_text(
                '{"1":{"class_type":"CLIPTextEncode","inputs":{"text":"prompt"}}}',
                encoding="utf-8",
            )
            env = {
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_WORKER_ID": "test-video-worker",
                "SAQLAIN_TTS_ENABLED": "0",
                "SAQLAIN_IMAGE_ENABLED": "1",
                "SAQLAIN_IMAGE_WORKFLOW_PATH": str(workflow),
                "SAQLAIN_IMAGE_PROMPT_NODE_ID": "1",
                "SAQLAIN_IMAGE_BASE_URL": "http://127.0.0.1:8188",
                "FFMPEG_BINARY": "ffmpeg",
            }
            with patch.dict(os.environ, env, clear=True):
                supervisor = build_supervisor()
            self.assertEqual(
                set(supervisor.worker.adapters),
                {"video-renderer", "storyboard-image-generator"},
            )
            self.assertIsInstance(
                supervisor.worker.adapters["storyboard-image-generator"],
                QueuedStoryboardImageAdapter,
            )

if __name__ == "__main__": unittest.main()
