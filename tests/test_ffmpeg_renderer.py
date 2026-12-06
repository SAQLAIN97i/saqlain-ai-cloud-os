import os
import tempfile
import unittest
from pathlib import Path

from src.video.ffmpeg_renderer import FFmpegRenderer


class FFmpegRendererTests(unittest.TestCase):
    def test_renders_storyboard_to_file_without_returning_video_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = root / "fake-ffmpeg"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "pathlib.Path(sys.argv[-1]).write_bytes(bytes([0,0,0,24]) + b'ftypisom' + b'fake')\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            renderer = FFmpegRenderer(str(fake), heartbeat_interval=0.01)
            result = renderer.render(
                {"title": "test", "scenes": [
                    {"duration_seconds": 1.0, "asset_ids": []},
                    {"duration_seconds": 2.0, "asset_ids": []},
                ]},
                lambda asset_id: b"",
                {"width": 720, "height": 1280, "fps": 24},
                lambda: True,
            )
            path = Path(result["output_path"])
            self.assertTrue(path.is_file())
            self.assertEqual(result["mime_type"], "video/mp4")
            self.assertEqual(result["output_bytes"], path.stat().st_size)
            self.assertNotIn("output_bytes_data", result)
            path.unlink()

    def test_stops_ffmpeg_when_queue_lease_is_lost(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "slow-ffmpeg"
            fake.write_text(
                "#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            renderer = FFmpegRenderer(str(fake), heartbeat_interval=0.01)
            with self.assertRaisesRegex(RuntimeError, "lease was lost"):
                renderer.render(
                    {"title": "test", "scenes": [{"duration_seconds": 1, "asset_ids": []}]},
                    lambda asset_id: b"",
                    {"width": 720, "height": 1280, "fps": 24},
                    lambda: False,
                )

    def test_rejects_non_image_scene_asset(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-ffmpeg"
            fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            renderer = FFmpegRenderer(str(fake))
            with self.assertRaisesRegex(ValueError, "supported images"):
                renderer.render(
                    {"title": "test", "scenes": [{"duration_seconds": 1, "asset_ids": ["asset"]}]},
                    lambda asset_id: b"not an image",
                    {"width": 720, "height": 1280, "fps": 24},
                    lambda: True,
                )


if __name__ == "__main__":
    unittest.main()
