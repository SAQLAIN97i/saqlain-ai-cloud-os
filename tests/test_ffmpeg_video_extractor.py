import tempfile
import unittest
from pathlib import Path

from src.multimodal.video_extractor import FFmpegVideoExtractor
from src.multimodal.config import build_local_video_extractor


class FFmpegVideoExtractorTests(unittest.TestCase):
    def make_tools(self, root: Path, *, duration="30.0", audio=True, frame_bytes=None):
        ffprobe = root / "ffprobe"
        ffprobe.write_text(
            "#!/usr/bin/env python3\n"
            f"print({duration!r})\n",
            encoding="utf-8",
        )
        ffprobe.chmod(0o755)

        ffmpeg = root / "ffmpeg"
        audio_script = (
            "    import wave\n"
            "    with wave.open(str(out), 'wb') as wav:\n"
            "        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)\n"
            "        wav.writeframes(b'\\x00\\x00' * 1600)\n"
        )
        frame_payload = frame_bytes if frame_bytes is not None else bytes([255, 216, 255]) + b"frame"
        script = (
            "#!/usr/bin/env python3\n"
            "import pathlib, sys\n"
            "args=sys.argv[1:]\n"
            "out=pathlib.Path(args[-1])\n"
            "if '-frames:v' in args:\n"
            f"    out.write_bytes({frame_payload!r})\n"
            "elif '-vn' in args:\n"
            + (audio_script if audio else "    sys.exit(1)\n")
        )
        ffmpeg.write_text(script, encoding="utf-8")
        ffmpeg.chmod(0o755)
        return str(ffmpeg), str(ffprobe)

    def test_extracts_evenly_spaced_frames_and_bounded_audio_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ffmpeg, ffprobe = self.make_tools(root)
            source = root / "private-video.mp4"
            source.write_bytes(b"video-source")
            extractor = FFmpegVideoExtractor(
                ffmpeg, ffprobe, max_frames=3, audio_sample_seconds=10,
                timeout_seconds=10,
            )
            result = extractor.extract_file(source, max_frames=20)
            self.assertEqual(result.duration_seconds, 30.0)
            self.assertEqual(len(result.frames), 3)
            self.assertEqual([frame.timestamp_seconds for frame in result.frames], [5.0, 15.0, 25.0])
            self.assertTrue(all(frame.mime_type == "image/jpeg" for frame in result.frames))
            self.assertIsNotNone(result.audio)
            self.assertEqual(result.audio_mime_type, "audio/wav")
            self.assertTrue(any("first 10 seconds" in warning for warning in result.warnings))

    def test_missing_audio_is_a_warning_not_a_video_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ffmpeg, ffprobe = self.make_tools(root, audio=False)
            source = root / "video.mp4"
            source.write_bytes(b"video")
            result = FFmpegVideoExtractor(
                ffmpeg, ffprobe, max_frames=2, audio_sample_seconds=5,
            ).extract_file(source, max_frames=2)
            self.assertEqual(len(result.frames), 2)
            self.assertIsNone(result.audio)
            self.assertTrue(any("audio track" in warning for warning in result.warnings))

    def test_total_media_budget_skips_extra_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frame = bytes([255, 216, 255]) + b"x" * 200_000
            ffmpeg, ffprobe = self.make_tools(root, frame_bytes=frame, audio=False)
            source = root / "video.mp4"
            source.write_bytes(b"video")
            result = FFmpegVideoExtractor(
                ffmpeg, ffprobe, max_frames=3, max_frame_bytes=250_000,
                max_total_bytes=300_000, audio_sample_seconds=0,
            ).extract_file(source, max_frames=3)
            self.assertEqual(len(result.frames), 1)
            self.assertTrue(any("media budget" in warning for warning in result.warnings))

    def test_invalid_duration_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ffmpeg, ffprobe = self.make_tools(root, duration="'nan'")
            source = root / "video.mp4"
            source.write_bytes(b"video")
            with self.assertRaisesRegex(ValueError, "duration"):
                FFmpegVideoExtractor(ffmpeg, ffprobe).extract_file(source, max_frames=1)

    def test_oversized_frames_are_not_sent_to_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ffmpeg, ffprobe = self.make_tools(root, frame_bytes=bytes([255, 216, 255]) + b"x" * 20000)
            source = root / "video.mp4"
            source.write_bytes(b"video")
            extractor = FFmpegVideoExtractor(
                ffmpeg, ffprobe, max_frames=1, max_frame_bytes=16384,
                audio_sample_seconds=0,
            )
            with self.assertRaisesRegex(RuntimeError, "usable video frames"):
                extractor.extract_file(source, max_frames=1)

    def test_video_extractor_factory_is_disabled_by_default_and_explicitly_opt_in(self):
        self.assertIsNone(build_local_video_extractor({}))
        extractor = build_local_video_extractor({
            "SAQLAIN_VIDEO_EXTRACTOR_ENABLED": "true",
            "SAQLAIN_FFMPEG_BINARY": "/opt/ffmpeg",
            "SAQLAIN_FFPROBE_BINARY": "/opt/ffprobe",
            "SAQLAIN_VIDEO_MAX_FRAMES": "8",
            "SAQLAIN_VIDEO_FRAME_WIDTH": "512",
            "SAQLAIN_VIDEO_MAX_TOTAL_BYTES": "10000000",
            "SAQLAIN_VIDEO_AUDIO_SAMPLE_SECONDS": "15",
            "SAQLAIN_VIDEO_EXTRACTION_TIMEOUT_SECONDS": "120",
        })
        self.assertIsInstance(extractor, FFmpegVideoExtractor)
        self.assertEqual(extractor.max_frames, 8)
        self.assertEqual(extractor.frame_width, 512)
        self.assertEqual(extractor.max_total_bytes, 10_000_000)
        self.assertEqual(extractor.audio_sample_seconds, 15)
        self.assertEqual(extractor.timeout_seconds, 120)

    def test_rejects_invalid_limits_and_missing_executables(self):
        with self.assertRaises(ValueError):
            FFmpegVideoExtractor(max_frames=0)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            source.write_bytes(b"video")
            extractor = FFmpegVideoExtractor("missing-ffmpeg-binary", "missing-ffprobe-binary")
            with self.assertRaisesRegex(RuntimeError, "not found"):
                extractor.extract_file(source, max_frames=1)


if __name__ == "__main__":
    unittest.main()
