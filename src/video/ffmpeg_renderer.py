"""FFmpeg storyboard renderer with optional Voicebox scene narration."""
from __future__ import annotations
import os, shutil, subprocess, tempfile, time, wave
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

class FFmpegRenderer:
    def __init__(self, ffmpeg_binary: str = "ffmpeg", heartbeat_interval: float = 2.0, speech_synthesizer=None):
        if not isinstance(ffmpeg_binary, str) or not ffmpeg_binary.strip():
            raise ValueError("An FFmpeg executable is required.")
        if not isinstance(heartbeat_interval, (int, float)) or heartbeat_interval <= 0:
            raise ValueError("Heartbeat interval must be positive.")
        self.ffmpeg_binary = ffmpeg_binary
        self.heartbeat_interval = float(heartbeat_interval)
        self.speech_synthesizer = speech_synthesizer

    def _binary(self):
        found = shutil.which(self.ffmpeg_binary)
        if found is None:
            raise RuntimeError("FFmpeg executable was not found on PATH.")
        return found

    @staticmethod
    def _image_extension(raw: bytes) -> str:
        if raw.startswith(b"\xff\xd8\xff"): return ".jpg"
        if raw.startswith(b"\x89PNG\r\n\x1a\n"): return ".png"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP": return ".webp"
        if raw.startswith((b"GIF87a", b"GIF89a")): return ".gif"
        raise ValueError("Storyboard scene assets must be valid supported images.")

    @staticmethod
    def _wav_duration(raw: bytes) -> float:
        try:
            with wave.open(BytesIO(raw), "rb") as audio:
                rate, frames = audio.getframerate(), audio.getnframes()
                if rate <= 0 or frames <= 0: raise ValueError
                return frames / float(rate)
        except (wave.Error, EOFError, ValueError) as exc:
            raise ValueError("Narration provider must return a valid non-empty WAV file.") from exc

    @staticmethod
    def _atempo_filters(speed: float) -> str:
        if not isinstance(speed, (int, float)) or isinstance(speed, bool) or not 0.25 <= speed <= 4.0:
            raise ValueError("Speech speed must be between 0.25 and 4.0.")
        remaining = float(speed)
        factors = []
        while remaining < 0.5:
            factors.append(0.5)
            remaining /= 0.5
        while remaining > 2.0:
            factors.append(2.0)
            remaining /= 2.0
        factors.append(remaining)
        return ",".join(f"atempo={factor:.8g}" for factor in factors)

    def _apply_audio_speed(self, binary: str, source: Path, target: Path,
                           speed: float, heartbeat: Callable[[], bool]) -> None:
        filters = self._atempo_filters(speed)
        self._run([
            binary, "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-filter:a", filters,
            "-c:a", "pcm_s16le", str(target),
        ], heartbeat)

    def _run(self, args, heartbeat):
        process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            while process.poll() is None:
                time.sleep(self.heartbeat_interval)
                if not heartbeat():
                    process.terminate()
                    try: process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise RuntimeError("Render job lease was lost during FFmpeg execution.")
            stderr = process.stderr.read() if process.stderr else b""
            if process.returncode != 0:
                raise RuntimeError("FFmpeg render failed: " + stderr.decode("utf-8", "replace")[-2000:])
        finally:
            if process.stderr: process.stderr.close()

    def render(self, project: dict[str, Any], asset_reader: Callable[[str], bytes], budget: dict[str, Any], heartbeat: Callable[[], bool]) -> dict[str, Any]:
        binary = self._binary()
        scenes = project.get("scenes")
        if not isinstance(scenes, list) or not scenes:
            raise ValueError("The storyboard contains no scenes.")
        output_fd, output_name = tempfile.mkstemp(prefix="saqlain-render-", suffix=".mp4")
        os.close(output_fd)
        output_path = Path(output_name)
        try:
            with tempfile.TemporaryDirectory(prefix="saqlain-render-assets-") as directory:
                root = Path(directory)
                durations, audio_paths = [], []
                for index, scene in enumerate(scenes):
                    base = float(scene["duration_seconds"])
                    audio_path, speech_duration = None, 0.0
                    narration = scene.get("narration", "")
                    if narration and narration.strip():
                        if self.speech_synthesizer is None:
                            raise RuntimeError("Storyboard narration requires an injected Voicebox TTS client.")
                        if not heartbeat():
                            raise RuntimeError("Render job lease was lost before narration generation.")
                        voice = scene.get("voice_profile") or None
                        speed = float(scene.get("speech_speed", 1.0))
                        if getattr(self.speech_synthesizer, "supports_scene_metadata", False):
                            options = {
                                "voice": voice,
                                "speed": speed,
                                "language": scene.get("language") or None,
                                "instructions": scene.get("delivery_style") or None,
                            }
                            if getattr(self.speech_synthesizer, "supports_owner_context", False):
                                # project is fetched by the queue adapter using the
                                # authoritative queue owner, not caller-supplied payload.
                                options["owner_id"] = project.get("owner_id")
                            generated = self.speech_synthesizer.synthesize(narration, **options)
                        elif voice is not None or speed != 1.0:
                            generated = self.speech_synthesizer.synthesize(narration, voice=voice, speed=speed)
                        else:
                            generated = self.speech_synthesizer.synthesize(narration)
                        raw = generated.get("audio_bytes") if isinstance(generated, dict) else None
                        if not isinstance(raw, bytes) or not raw:
                            raise ValueError("Speech synthesizer returned no audio bytes.")
                        speech_duration = self._wav_duration(raw)
                        declared = generated.get("duration_seconds")
                        if declared is not None and abs(float(declared) - speech_duration) > 0.1:
                            raise ValueError("Speech synthesizer audio duration metadata is inconsistent.")
                        audio_path = root / f"narration-{index}.wav"
                        audio_path.write_bytes(raw)
                        if speed != 1.0 and not getattr(self.speech_synthesizer, "handles_speed", True):
                            adjusted_path = root / f"narration-{index}-tempo.wav"
                            self._apply_audio_speed(binary, audio_path, adjusted_path, speed, heartbeat)
                            speech_duration = self._wav_duration(adjusted_path.read_bytes())
                            audio_path.unlink(missing_ok=True)
                            audio_path = adjusted_path
                        if not heartbeat():
                            raise RuntimeError("Render job lease was lost after narration generation.")
                    durations.append(max(base, speech_duration + (0.25 if speech_duration else 0)))
                    audio_paths.append(audio_path)

                total = sum(durations)
                duration_limit = budget.get("max_duration_seconds")
                if duration_limit is not None and total > duration_limit:
                    raise ValueError("Narration-extended storyboard exceeds the render duration budget.")

                args = [binary, "-hide_banner", "-loglevel", "error", "-y"]
                for index, (scene, duration) in enumerate(zip(scenes, durations)):
                    ids = scene.get("asset_ids") or []
                    if ids:
                        raw = asset_reader(ids[0])
                        if not isinstance(raw, bytes) or not raw:
                            raise ValueError("A referenced scene image is empty.")
                        image = root / f"scene-{index}{self._image_extension(raw)}"
                        image.write_bytes(raw)
                        args.extend(["-loop", "1", "-framerate", str(budget["fps"]), "-t", f"{duration:.3f}", "-i", str(image)])
                    else:
                        color = "0x202938" if index % 2 == 0 else "0x34445c"
                        src = f"color=c={color}:s={budget['width']}x{budget['height']}:r={budget['fps']}:d={duration:.3f}"
                        args.extend(["-f", "lavfi", "-i", src])

                for path, duration in zip(audio_paths, durations):
                    if path is None:
                        args.extend(["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration:.3f}"])
                    else:
                        args.extend(["-i", str(path)])

                filters, labels = [], []
                count = len(scenes)
                for i, duration in enumerate(durations):
                    v, a = f"v{i}", f"a{i}"
                    filters.append(f"[{i}:v]scale={budget['width']}:{budget['height']}:force_original_aspect_ratio=decrease,pad={budget['width']}:{budget['height']}:(ow-iw)/2:(oh-ih)/2,fps={budget['fps']},setsar=1,format=yuv420p,trim=duration={duration:.3f},setpts=PTS-STARTPTS[{v}]")
                    filters.append(f"[{count+i}:a]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[{a}]")
                    labels.extend([f"[{v}]", f"[{a}]"])
                filters.append("".join(labels) + f"concat=n={count}:v=1:a=1[outv][outa]")
                args.extend(["-filter_complex", ";".join(filters), "-map", "[outv]", "-map", "[outa]", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total:.3f}", str(output_path)])
                self._run(args, heartbeat)
                if not output_path.is_file() or output_path.stat().st_size == 0:
                    raise RuntimeError("FFmpeg completed without producing a video.")
                return {"output_path": str(output_path), "output_bytes": output_path.stat().st_size, "mime_type": "video/mp4", "filename": f"{project.get('title', 'video')}.mp4", "duration_seconds": round(total, 3), "narrated_scenes": sum(p is not None for p in audio_paths)}
        except Exception:
            output_path.unlink(missing_ok=True)
            raise
