import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from src.deployment.video_worker import build_supervisor
from src.video.render_queue import QueuedVideoRenderAdapter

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

if __name__ == "__main__": unittest.main()
