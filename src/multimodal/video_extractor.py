"""Trusted file-based FFmpeg sampler for large uploaded videos.

The caller must materialize an owner-checked asset into a private temporary
directory before invoking this adapter. No shell, URLs or caller-supplied
FFmpeg arguments are accepted.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from src.multimodal.pipeline import (
    ExtractedFrame,
    ExtractedVideo,
    MAX_VIDEO_DURATION_SECONDS,
    MAX_EXTRACTED_AUDIO_BYTES,
)


class FFmpegVideoExtractor:
    """Extract timestamped keyframes and a short audio sample from a video file."""

    def __init__(
        self,
        ffmpeg_binary: str = "ffmpeg",
        ffprobe_binary: str = "ffprobe",
        *,
        max_frames: int = 12,
        frame_width: int = 640,
        max_frame_bytes: int = 1_000_000,
        max_total_bytes: int = 12_000_000,
        audio_sample_seconds: int = 30,
        timeout_seconds: int = 300,
    ):
        for name, value in (("ffmpeg_binary", ffmpeg_binary), ("ffprobe_binary", ffprobe_binary)):
            if not isinstance(value, str) or not value.strip() or len(value) > 500:
                raise ValueError(f"{name} must be a trusted executable name or path.")
        if not isinstance(max_frames, int) or isinstance(max_frames, bool) or not 1 <= max_frames <= 31:
            raise ValueError("Video frame sample count must be between 1 and 31 (the Omni adapter allows 32 media parts including audio).")
        if not isinstance(frame_width, int) or isinstance(frame_width, bool) or not 160 <= frame_width <= 1920:
            raise ValueError("Video frame width must be between 160 and 1920 pixels.")
        if not isinstance(max_frame_bytes, int) or isinstance(max_frame_bytes, bool) or not 16_384 <= max_frame_bytes <= 8_000_000:
            raise ValueError("Maximum extracted frame size must be between 16 KiB and 8 MB.")
        if not isinstance(max_total_bytes, int) or isinstance(max_total_bytes, bool) or not 256_000 <= max_total_bytes <= 14_000_000:
            raise ValueError("Total extracted media budget must be between 256 KB and 14 MB.")
        if not isinstance(audio_sample_seconds, int) or isinstance(audio_sample_seconds, bool) or not 0 <= audio_sample_seconds <= 60:
            raise ValueError("Audio sample duration must be between 0 and 60 seconds.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 1800:
            raise ValueError("FFmpeg extraction timeout must be between 1 and 1800 seconds.")
        self.ffmpeg_binary = ffmpeg_binary
        self.ffprobe_binary = ffprobe_binary
        self.max_frames = max_frames
        self.frame_width = frame_width
        self.max_frame_bytes = max_frame_bytes
        self.max_total_bytes = max_total_bytes
        self.audio_sample_seconds = audio_sample_seconds
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _resolve(binary: str) -> str:
        resolved = shutil.which(binary)
        if resolved is None:
            raise RuntimeError("Configured FFmpeg/FFprobe executable was not found.")
        return resolved

    def _run(self, args: list[str], *, stdout=subprocess.DEVNULL) -> bytes:
        try:
            result = subprocess.run(
                args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE,
                timeout=self.timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("FFmpeg video extraction exceeded its configured timeout.") from exc
        except OSError as exc:
            raise RuntimeError("Unable to start the configured FFmpeg video extractor.") from exc
        if result.returncode != 0:
            detail = (result.stderr or b"").decode("utf-8", "replace")[-1000:]
            raise RuntimeError("FFmpeg video extraction failed." + ((" " + detail) if detail else ""))
        return result.stdout if isinstance(result.stdout, bytes) else b""

    def _duration(self, ffprobe: str, source: Path) -> float:
        raw = self._run([
            ffprobe, "-protocol_whitelist", "file,pipe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(source),
        ], stdout=subprocess.PIPE)
        try:
            duration = float(raw.decode("ascii").strip())
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("FFprobe returned an invalid video duration.") from exc
        if not math.isfinite(duration) or duration <= 0 or duration > MAX_VIDEO_DURATION_SECONDS:
            raise ValueError("Video duration is outside the supported analysis range.")
        return duration

    @staticmethod
    def _valid_wav(path: Path) -> bool:
        try:
            with wave.open(str(path), "rb") as audio:
                return audio.getnframes() > 0 and audio.getframerate() > 0
        except (OSError, wave.Error, EOFError):
            return False

    def extract_file(self, source_path: str | Path, *, max_frames: int) -> ExtractedVideo:
        """Sample frames/audio from a trusted private file path without reading source into RAM."""
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise ValueError("Materialized video file is unavailable.")
        if not isinstance(max_frames, int) or isinstance(max_frames, bool) or not 1 <= max_frames <= 96:
            raise ValueError("Requested video frame count must be between 1 and 96.")
        ffmpeg = self._resolve(self.ffmpeg_binary)
        ffprobe = self._resolve(self.ffprobe_binary)
        duration = self._duration(ffprobe, source)
        frame_count = min(self.max_frames, max_frames)
        frames = []
        warnings = []
        total_bytes = 0

        with tempfile.TemporaryDirectory(prefix="saqlain-video-samples-") as directory:
            root = Path(directory)
            for index in range(frame_count):
                timestamp = duration * (index + 0.5) / frame_count
                output = root / f"frame-{index:03d}.jpg"
                args = [
                    ffmpeg, "-nostdin", "-protocol_whitelist", "file,pipe", "-hide_banner", "-loglevel", "error", "-y",
                    "-ss", f"{timestamp:.3f}", "-i", str(source),
                    "-frames:v", "1", "-an", "-vf", f"scale={self.frame_width}:-2",
                    "-q:v", "7", str(output),
                ]
                try:
                    self._run(args)
                    if not output.is_file():
                        warnings.append(f"Frame at {timestamp:.1f}s was not produced.")
                        continue
                    size = output.stat().st_size
                    if size <= 0 or size > self.max_frame_bytes:
                        warnings.append(f"Frame at {timestamp:.1f}s exceeded the frame-size budget.")
                        continue
                    if total_bytes + size > self.max_total_bytes:
                        warnings.append("Additional frames were skipped to stay within the model media budget.")
                        continue
                    frame_data = output.read_bytes()
                    frames.append(ExtractedFrame(timestamp, frame_data, "image/jpeg"))
                    total_bytes += len(frame_data)
                except RuntimeError:
                    warnings.append(f"Frame at {timestamp:.1f}s could not be decoded.")

            if not frames:
                raise RuntimeError("FFmpeg could not extract any usable video frames.")

            audio = None
            remaining_bytes = max(0, self.max_total_bytes - total_bytes)
            sample_seconds = min(self.audio_sample_seconds, max(0, (remaining_bytes - 64) // 32_000))
            if self.audio_sample_seconds and sample_seconds > 0:
                audio_path = root / "audio-sample.wav"
                audio_args = [
                    ffmpeg, "-nostdin", "-protocol_whitelist", "file,pipe", "-hide_banner", "-loglevel", "error", "-y",
                    "-ss", "0", "-i", str(source), "-t", str(sample_seconds),
                    "-map", "0:a:0?", "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(audio_path),
                ]
                try:
                    self._run(audio_args)
                    if audio_path.is_file() and audio_path.stat().st_size <= min(MAX_EXTRACTED_AUDIO_BYTES, remaining_bytes) and self._valid_wav(audio_path):
                        audio = audio_path.read_bytes()
                        total_bytes += len(audio)
                        if duration > sample_seconds:
                            warnings.append(
                                f"Audio understanding sampled the first {sample_seconds} seconds only."
                            )
                    else:
                        warnings.append("No valid audio sample was available in the video.")
                except RuntimeError:
                    warnings.append("The video audio track could not be decoded.")
            elif self.audio_sample_seconds:
                warnings.append("Audio sampling was skipped because the remaining media budget was too small.")

        return ExtractedVideo(
            duration, tuple(frames), audio, "audio/wav", tuple(warnings),
        )

    def extract(self, video_bytes: bytes, *, max_frames: int) -> ExtractedVideo:
        """Compatibility path for callers that already hold video bytes in memory."""
        if not isinstance(video_bytes, bytes) or not video_bytes:
            raise ValueError("Video bytes must be non-empty.")
        with tempfile.TemporaryDirectory(prefix="saqlain-video-input-") as directory:
            source = Path(directory) / "input-video"
            source.write_bytes(video_bytes)
            return self.extract_file(source, max_frames=max_frames)
