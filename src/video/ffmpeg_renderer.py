"""FFmpeg-based still-image storyboard renderer.

Only fixed FFmpeg arguments are constructed here; user text is never interpreted
as a command, filter expression, or filesystem path.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable


class FFmpegRenderer:
    def __init__(self, ffmpeg_binary: str = "ffmpeg", heartbeat_interval: float = 2.0):
        if not isinstance(ffmpeg_binary, str) or not ffmpeg_binary.strip():
            raise ValueError("An FFmpeg executable is required.")
        if not isinstance(heartbeat_interval, (int, float)) or heartbeat_interval <= 0:
            raise ValueError("Heartbeat interval must be positive.")
        self.ffmpeg_binary = ffmpeg_binary
        self.heartbeat_interval = float(heartbeat_interval)

    def _binary(self) -> str:
        found = shutil.which(self.ffmpeg_binary)
        if found is None:
            raise RuntimeError("FFmpeg executable was not found on PATH.")
        return found

    @staticmethod
    def _image_extension(raw: bytes) -> str:
        if raw.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return ".webp"
        if raw.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        raise ValueError("Storyboard scene assets must be valid supported images.")

    def render(self, project: dict[str, Any], asset_reader: Callable[[str], bytes],
               budget: dict[str, Any], heartbeat: Callable[[], bool]) -> dict[str, Any]:
        binary = self._binary()
        scenes = project.get("scenes")
        if not isinstance(scenes, list) or not scenes:
            raise ValueError("The storyboard contains no scenes.")
        output_fd, output_name = tempfile.mkstemp(prefix="saqlain-render-", suffix=".mp4")
        os.close(output_fd)
        output_path = Path(output_name)
        with tempfile.TemporaryDirectory(prefix="saqlain-render-assets-") as directory:
            root = Path(directory)
            args = [binary, "-hide_banner", "-loglevel", "error", "-y"]
            durations = []
            for index, scene in enumerate(scenes):
                duration = float(scene["duration_seconds"])
                durations.append(duration)
                asset_ids = scene.get("asset_ids") or []
                if asset_ids:
                    raw = asset_reader(asset_ids[0])
                    if not isinstance(raw, bytes) or not raw:
                        raise ValueError("A referenced scene image is empty.")
                    extension = self._image_extension(raw)
                    image_path = root / f"scene-{index}{extension}"
                    image_path.write_bytes(raw)
                    args.extend(["-loop", "1", "-framerate", str(budget["fps"]),
                                 "-t", f"{duration:.3f}", "-i", str(image_path)])
                else:
                    color = ("0x202938" if index % 2 == 0 else "0x34445c")
                    source = f"color=c={color}:s={budget['width']}x{budget['height']}:r={budget['fps']}:d={duration:.3f}"
                    args.extend(["-f", "lavfi", "-i", source])

            filters = []
            labels = []
            for index, duration in enumerate(durations):
                label = f"v{index}"
                filters.append(
                    f"[{index}:v]scale={budget['width']}:{budget['height']}:"
                    f"force_original_aspect_ratio=decrease,"
                    f"pad={budget['width']}:{budget['height']}:(ow-iw)/2:(oh-ih)/2,"
                    f"fps={budget['fps']},setsar=1,format=yuv420p,"
                    f"trim=duration={duration:.3f},setpts=PTS-STARTPTS[{label}]"
                )
                labels.append(f"[{label}]")
            filters.append("".join(labels) + f"concat=n={len(scenes)}:v=1:a=0[outv]")
            args.extend([
                "-filter_complex", ";".join(filters), "-map", "[outv]",
                "-an", "-c:v", "libx264", "-preset", "veryfast",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                "-t", f"{sum(durations):.3f}", str(output_path),
            ])
            process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                while process.poll() is None:
                    time.sleep(self.heartbeat_interval)
                    if not heartbeat():
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        raise RuntimeError("Render job lease was lost during FFmpeg execution.")
                stderr = process.stderr.read() if process.stderr else b""
                if process.returncode != 0:
                    detail = stderr.decode("utf-8", "replace")[-2000:]
                    raise RuntimeError("FFmpeg render failed: " + detail)
            finally:
                if process.stderr:
                    process.stderr.close()
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise RuntimeError("FFmpeg completed without producing a video.")
            # The adapter consumes this path before the temporary directory closes.
            return {
                "output_path": str(output_path),
                "output_bytes": output_path.stat().st_size,
                "mime_type": "video/mp4",
                "filename": f"{project.get('title', 'video')}.mp4",
            }
