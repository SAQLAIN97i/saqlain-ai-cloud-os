import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.multimodal.image_generation import (
    ComfyUIImageProvider,
    LocalAIImageProvider,
    GeneratedImage,
    QueuedStoryboardImageAdapter,
    StoryboardImageGenerator,
    enqueue_storyboard_image_generation,
)
from src.video.assets import MediaAssetStore
from src.video.projects import VideoProjectStore
from src.jobs.sqlite_queue import SQLiteJobQueue

PNG = b"\x89PNG\r\n\x1a\n" + b"valid-png-fixture"
PROMPT_ID = "12345678-1234-1234-1234-123456789abc"

class FakeResponse:
    def __init__(self, payload, content_type="application/json"):
        self.payload = payload
        self.headers = {"Content-Type": content_type}
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, size=-1): return self.payload[:size]

class ComfyUIImageTests(unittest.TestCase):
    def setUp(self):
        self.workflow = {
            "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "positive"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "negative"}},
            "3": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512}},
            "4": {"class_type": "KSampler", "inputs": {"seed": 1}},
        }

    def provider(self, **kwargs):
        return ComfyUIImageProvider(
            self.workflow, prompt_node_id="1", negative_prompt_node_id="2",
            size_node_id="3", seed_node_id="4", timeout_seconds=5,
            poll_interval_seconds=0.1, **kwargs,
        )

    def test_local_comfyui_submits_trusted_workflow_polls_and_downloads_output(self):
        history = {PROMPT_ID: {
            "status": {"status_str": "success", "completed": True},
            "outputs": {"9": {"images": [{"filename": "scene.png", "subfolder": "", "type": "output"}]}},
        }}
        responses = [
            FakeResponse(json.dumps({"prompt_id": PROMPT_ID}).encode()),
            FakeResponse(json.dumps(history).encode()),
            FakeResponse(PNG, "image/png"),
        ]
        with patch("src.multimodal.image_generation._open_local", side_effect=responses) as mocked:
            result = self.provider().generate(
                "A cheerful 3D cat in a sunny room", negative_prompt="blurry",
                width=720, height=1280, seed=42,
            )
        self.assertEqual(result.mime_type, "image/png")
        self.assertEqual(result.image_bytes, PNG)
        self.assertEqual(result.seed, 42)
        self.assertEqual(mocked.call_count, 3)
        submitted = json.loads(mocked.call_args_list[0].args[0].data.decode())
        self.assertEqual(submitted["prompt"]["1"]["inputs"]["text"], "A cheerful 3D cat in a sunny room")
        self.assertEqual(submitted["prompt"]["2"]["inputs"]["text"], "blurry")
        self.assertEqual(submitted["prompt"]["3"]["inputs"]["width"], 720)
        self.assertEqual(submitted["prompt"]["3"]["inputs"]["height"], 1280)
        self.assertEqual(submitted["prompt"]["4"]["inputs"]["seed"], 42)
        self.assertEqual(mocked.call_args_list[2].args[0].full_url.split("?", 1)[0], "http://127.0.0.1:8188/view")

    def test_comfyui_rejects_unsafe_output_filename_before_download(self):
        history = {PROMPT_ID: {
            "status": {"status_str": "success", "completed": True},
            "outputs": {"9": {"images": [{"filename": "../private.png", "subfolder": "", "type": "output"}]}},
        }}
        responses = [
            FakeResponse(json.dumps({"prompt_id": PROMPT_ID}).encode()),
            FakeResponse(json.dumps(history).encode()),
        ]
        with patch("src.multimodal.image_generation._open_local", side_effect=responses) as mocked:
            with self.assertRaisesRegex(RuntimeError, "unsafe image filename"):
                self.provider().generate("cat", width=720, height=1280)
        self.assertEqual(mocked.call_count, 2)

    def test_comfyui_stops_waiting_when_worker_lease_is_lost(self):
        with patch("src.multimodal.image_generation._open_local",
                   return_value=FakeResponse(json.dumps({"prompt_id": PROMPT_ID}).encode())) as mocked:
            with self.assertRaisesRegex(RuntimeError, "lease was lost"):
                self.provider().generate("cat", width=720, height=1280, heartbeat=lambda: False)
        self.assertEqual(mocked.call_count, 1)

    def test_comfyui_rejects_remote_server_and_invalid_workflow_mapping(self):
        with self.assertRaises(ValueError):
            self.provider(base_url="https://remote.example")
        with self.assertRaises(ValueError):
            ComfyUIImageProvider(self.workflow, prompt_node_id="999")

    def test_comfyui_validates_dimensions_seed_and_prompt(self):
        provider = self.provider()
        for width, height in ((720, 1280), (1024, 1024)):
            provider._dimensions(width, height)
        with self.assertRaises(ValueError): provider._dimensions(700, 1280)
        with self.assertRaises(ValueError): provider.generate("cat", width=720, height=1280, seed=-1)
        with self.assertRaises(ValueError): provider.generate("", width=720, height=1280)

class LocalAIImageTests(unittest.TestCase):
    def test_localai_image_generation_uses_private_openai_api_and_validates_output(self):
        response = FakeResponse(json.dumps({
            "data": [{"b64_json": base64.b64encode(PNG).decode("ascii")}],
        }).encode())
        provider = LocalAIImageProvider(
            "stable-diffusion-3-medium",
            base_url="http://localai:8080",
            api_key="private-local-key",
            timeout_seconds=5,
        )
        with patch("src.multimodal.image_generation._open_local", return_value=response) as mocked:
            result = provider.generate(
                "A cute cat", negative_prompt="blurry",
                width=720, height=1280, seed=42,
            )
        self.assertEqual(result.model_id, "stable-diffusion-3-medium")
        self.assertEqual(result.image_bytes, PNG)
        self.assertEqual(result.mime_type, "image/png")
        request = mocked.call_args.args[0]
        self.assertEqual(request.full_url, "http://localai:8080/v1/images/generations")
        self.assertEqual(request.get_header("Authorization"), "Bearer private-local-key")
        payload = json.loads(request.data.decode())
        self.assertEqual(payload["size"], "720x1280")
        self.assertEqual(payload["negative_prompt"], "blurry")
        self.assertEqual(payload["seed"], 42)
        self.assertEqual(payload["response_format"], "b64_json")

    def test_localai_image_provider_rejects_untrusted_endpoint_and_lost_lease(self):
        with self.assertRaises(ValueError):
            LocalAIImageProvider("model", base_url="http://192.168.1.2:8080")
        provider = LocalAIImageProvider("model")
        with self.assertRaisesRegex(RuntimeError, "lease was lost"):
            provider.generate("cat", heartbeat=lambda: False)


class StoryboardImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.assets = MediaAssetStore(root / "assets")
        self.projects = VideoProjectStore(root / "projects.json")
        self.project = self.projects.create("owner:a", "Cat short", "9:16", [{
            "visual_prompt": "A curious cat enters a sunny room", "duration_seconds": 4,
        }])

    def tearDown(self): self.temp.cleanup()

    def test_generator_saves_private_image_and_attaches_it_to_scene(self):
        class FakeProvider:
            def generate(self, prompt, **kwargs):
                self.prompt = prompt
                self.kwargs = kwargs
                return GeneratedImage("flux-local", PROMPT_ID, 123, "image/png", PNG)
        provider = FakeProvider()
        generator = StoryboardImageGenerator(self.projects, self.assets, provider)
        result = generator.generate_scene_image("owner:a", self.project["id"], 1)
        self.assertEqual(provider.prompt, "A curious cat enters a sunny room")
        self.assertEqual(result["asset"]["mime_type"], "image/png")
        stored = self.assets.read_bytes("owner:a", result["asset"]["id"])
        self.assertEqual(stored[1], PNG)
        updated = self.projects.get("owner:a", self.project["id"])
        self.assertEqual(updated["scenes"][0]["asset_ids"][0], result["asset"]["id"])
        self.assertIsNone(self.projects.get("owner:b", self.project["id"]))

    def test_queue_image_generation_checks_project_owner_and_scene(self):
        queue = SQLiteJobQueue(Path(self.temp.name) / "jobs.sqlite3")
        job = enqueue_storyboard_image_generation(queue, self.projects, "owner:a", self.project["id"], 1)
        self.assertEqual(job["agent_id"], "storyboard-image-generator")
        self.assertEqual(job["owner_id"], "owner:a")
        self.assertEqual(job["payload"]["prompt_override"], "A curious cat enters a sunny room")
        with self.assertRaises(LookupError):
            enqueue_storyboard_image_generation(queue, self.projects, "owner:b", self.project["id"], 1)
        with self.assertRaises(IndexError):
            enqueue_storyboard_image_generation(queue, self.projects, "owner:a", self.project["id"], 2)

    def test_queued_adapter_requires_worker_injected_owner(self):
        class FakeGenerator:
            def generate_scene_image(self, owner_id, project_id, scene_number, **kwargs):
                return {"owner_id": owner_id, "project_id": project_id, "scene_number": scene_number}
        adapter = QueuedStoryboardImageAdapter(FakeGenerator())
        payload = {"project_id": self.project["id"], "scene_number": 1}
        with self.assertRaises(ValueError): adapter.execute(payload, lambda: True)
        payload["__job_owner_id"] = "owner:a"
        result = adapter.execute(payload, lambda: True)
        self.assertEqual(result["owner_id"], "owner:a")

if __name__ == "__main__": unittest.main()
