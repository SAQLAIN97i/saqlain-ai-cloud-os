import json
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO

from src.video.voicebox_tts import VoiceboxTTS


def wav_bytes(seconds=0.25):
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * int(8000 * seconds))
    return output.getvalue()


class VoiceboxTTSTests(unittest.TestCase):
    def test_posts_openai_compatible_request_and_returns_wav_duration(self):
        captured = {}
        audio = wav_bytes()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                captured["path"] = self.path
                captured["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                self.wfile.write(audio)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = VoiceboxTTS(f"http://127.0.0.1:{server.server_port}", model="tts-1", voice="Morgan")
            result = client.synthesize("Hello from the storyboard.", voice="Asha", speed=1.25)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        self.assertEqual(captured["path"], "/v1/audio/speech")
        self.assertEqual(captured["body"]["voice"], "Asha")
        self.assertEqual(captured["body"]["speed"], 1.25)
        self.assertEqual(captured["body"]["input"], "Hello from the storyboard.")
        self.assertEqual(result["mime_type"], "audio/wav")
        self.assertAlmostEqual(result["duration_seconds"], 0.25)

    def test_rejects_empty_text_and_non_wav_response(self):
        client = VoiceboxTTS()
        with self.assertRaises(ValueError):
            client.synthesize(" ")
        with self.assertRaises(ValueError):
            client.synthesize("Hello", speed=5)
        with self.assertRaisesRegex(ValueError, "valid, non-empty WAV"):
            client.wav_duration(b"not audio")


if __name__ == "__main__":
    unittest.main()
