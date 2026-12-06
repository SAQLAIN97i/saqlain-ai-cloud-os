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


    def test_voicebox_narration_is_muxed_and_scene_extends(self):
        import wave
        from io import BytesIO

        audio_buffer = BytesIO()
        with wave.open(audio_buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(bytes(8000))

        class FakeSpeech:
            def synthesize(self, text, **options):
                self.options = options
                return {"audio_bytes": audio_buffer.getvalue(), "duration_seconds": 0.5}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args_file = root / "args.txt"
            fake = root / "fake-ffmpeg"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                f"pathlib.Path({str(args_file)!r}).write_text(' '.join(sys.argv[1:]))\n"
                "pathlib.Path(sys.argv[-1]).write_bytes(bytes([0,0,0,24]) + b'ftypisom' + b'fake')\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            renderer = FFmpegRenderer(str(fake), heartbeat_interval=0.01, speech_synthesizer=FakeSpeech())
            result = renderer.render(
                {"title": "voice", "scenes": [
                    {"narration": "Hello", "duration_seconds": 0.5, "asset_ids": [], "voice_profile": "Asha", "language": "hi-IN", "speech_speed": 1.25, "delivery_style": "Cheerful"},
                    {"narration": "", "duration_seconds": 1.0, "asset_ids": []},
                ]},
                lambda asset_id: b"",
                {"width": 720, "height": 1280, "fps": 24, "max_duration_seconds": 10},
                lambda: True,
            )
            args = args_file.read_text()
            self.assertIn("narration-0.wav", args)
            self.assertIn("anullsrc=r=48000:cl=stereo", args)
            self.assertIn("concat=n=2:v=1:a=1", args)
            self.assertIn("-c:a aac", args)
            self.assertAlmostEqual(result["duration_seconds"], 1.75)
            self.assertEqual(result["narrated_scenes"], 1)
            self.assertEqual(renderer.speech_synthesizer.options, {"voice": "Asha", "speed": 1.25})
            Path(result["output_path"]).unlink()


    def test_moss_tts_adapter_receives_scene_language_and_style(self):
        import base64
        import json
        import wave
        from io import BytesIO
        from unittest.mock import patch
        from src.multimodal.providers.tts import MossTTSProvider, MossTTSRendererAdapter
        from src.video.assets import MediaAssetStore

        audio_buffer = BytesIO()
        with wave.open(audio_buffer, "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(bytes(19200))
        audio = audio_buffer.getvalue()

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return audio[:size]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = MediaAssetStore(root / "assets")
            reference = assets.save_base64("owner:a", "asha.wav", "audio/wav",
                                           base64.b64encode(audio).decode())
            provider = MossTTSProvider(assets)
            adapter = MossTTSRendererAdapter(
                provider, None,
                voice_profiles={"asha": {
                    "reference_asset_id": reference["id"],
                    "reference_transcript": "Namaste, how are you?",
                }},
            )
            fake = root / "fake-ffmpeg"
            args_file = root / "args.txt"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys, shutil\n"
                f"pathlib.Path({str(args_file)!r}).write_text(' '.join(sys.argv[1:]) + '\\n', mode='a')\n"
                "if '-filter:a' in sys.argv:\n"
                "    shutil.copyfile(sys.argv[sys.argv.index('-i')+1], sys.argv[-1])\n"
                "else:\n"
                "    pathlib.Path(sys.argv[-1]).write_bytes(bytes([0,0,0,24]) + b'ftypisom' + b'fake')\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            renderer = FFmpegRenderer(str(fake), heartbeat_interval=0.01, speech_synthesizer=adapter)
            with patch("src.multimodal.providers.tts._open_local", return_value=FakeResponse()) as mocked:
                result = renderer.render(
                    {"title": "Hindi", "owner_id": "owner:a", "scenes": [{
                        "narration": "Namaste dosto", "duration_seconds": 0.1,
                        "asset_ids": [], "voice_profile": "asha", "language": "hi-IN",
                        "speech_speed": 1.25, "delivery_style": "Warm documentary narration",
                    }]},
                    lambda _: b"", {"width": 720, "height": 1280, "fps": 24}, lambda: True,
                )
            payload = json.loads(mocked.call_args.args[0].data.decode())
            self.assertEqual(payload["language"], "Hindi")
            self.assertEqual(payload["instructions"], "Warm documentary narration")
            self.assertEqual(payload["ref_text"], "Namaste, how are you?")
            self.assertIn("atempo=1.25", args_file.read_text())
            self.assertAlmostEqual(result["duration_seconds"], 0.35, places=2)
            Path(result["output_path"]).unlink()


    def test_atempo_filters_cover_full_storyboard_speed_range(self):
        self.assertEqual(FFmpegRenderer._atempo_filters(0.25), "atempo=0.5,atempo=0.5")
        self.assertEqual(FFmpegRenderer._atempo_filters(1.25), "atempo=1.25")
        self.assertEqual(FFmpegRenderer._atempo_filters(4.0), "atempo=2,atempo=2")
        for speed in (0.1, 4.1, float("nan")):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                FFmpegRenderer._atempo_filters(speed)

    def test_narration_requires_voicebox_and_respects_duration_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-ffmpeg"
            fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "requires an injected Voicebox"):
                FFmpegRenderer(str(fake)).render(
                    {"title": "x", "scenes": [{"narration": "Hello", "duration_seconds": 1}]},
                    lambda _: b"", {"width": 720, "height": 1280, "fps": 24}, lambda: True,
                )



if __name__ == "__main__":
    unittest.main()
