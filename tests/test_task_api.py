import base64
import io
import json
import os
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from src.auth.identity import Actor, TokenAuthenticator
from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.tasks.api import create_app
from src.tasks.store import TaskStore
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.video.assets import MediaAssetStore
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.models import PerceptionResult
from src.multimodal.pipeline import PerceptionService
from src.multimodal.router import ProviderRouter


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.store = TaskStore(root / "tasks.json")
        self.approvals = ApprovalStore(root / "approvals.json")
        self.agents = AgentRegistry(root / "agents.json")
        self.queue = SQLiteJobQueue(root / "jobs.sqlite3")
        self.outputs = RenderOutputStore(root / "render-outputs")
        self.video_projects = VideoProjectStore(root / "video-projects.json")
        self.media_assets = MediaAssetStore(root / "media-assets")
        class IdleWorker:
            def run_once(self):
                return None
        self.supervisor = WorkerSupervisor(IdleWorker())
        self.app = create_app(self.store, "test-secret", self.approvals, self.agents,
                              authenticated_actor="human:saqlain", job_queue=self.queue,
                              worker_supervisor=self.supervisor,
                              render_output_store=self.outputs, video_project_store=self.video_projects,
                              media_asset_store=self.media_assets)

    def tearDown(self):
        self.temp_dir.cleanup()

    def request(self, method="GET", path="/health", payload=None, token="test-secret"):
        body = b"" if payload is None else json.dumps(payload).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": f"Bearer {token}" if token else "",
            "wsgi.input": io.BytesIO(body),
        })
        captured = {}
        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        result = b"".join(self.app(environ, start_response))
        return captured, json.loads(result.decode())



    def request_raw(self, method="GET", path="/health", payload=None, token="test-secret", range_header=None):
        body = b"" if payload is None else json.dumps(payload).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": f"Bearer {token}" if token else "",
            "wsgi.input": io.BytesIO(body),
        })
        if range_header:
            environ["HTTP_RANGE"] = range_header
        captured = {}
        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        result = b"".join(self.app(environ, start_response))
        return captured, result

    def test_raw_streaming_media_upload_accepts_large_video_and_is_owner_scoped(self):
        raw = b"\x00\x00\x00\x18ftypisom" + b"v" * 5_100_000
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST", "PATH_INFO": "/media/assets",
            "CONTENT_LENGTH": str(len(raw)), "CONTENT_TYPE": "video/mp4",
            "HTTP_X_FILENAME": "long%20clip.mp4",
            "HTTP_AUTHORIZATION": "Bearer test-secret",
            "wsgi.input": io.BytesIO(raw),
        })
        captured = {}
        body = b"".join(self.app(environ, lambda status, headers: captured.update(status=status)))
        result = json.loads(body.decode())
        self.assertTrue(captured["status"].startswith("201"))
        self.assertGreater(result["asset"]["size_bytes"], 5_000_000)
        self.assertEqual(result["asset"]["filename"], "long clip.mp4")
        stored = self.media_assets.read_bytes("human:saqlain", result["asset"]["id"])
        self.assertEqual(stored[1], raw)
        self.assertIsNone(self.media_assets.read_bytes("user:other", result["asset"]["id"]))

    def test_raw_streaming_media_upload_requires_auth_and_can_use_configured_limit(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * 128
        denied = {}
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST", "PATH_INFO": "/media/assets",
            "CONTENT_LENGTH": str(len(raw)), "CONTENT_TYPE": "image/png",
            "HTTP_X_FILENAME": "photo.png", "HTTP_AUTHORIZATION": "",
            "wsgi.input": io.BytesIO(raw),
        })
        response = b"".join(self.app(environ, lambda status, headers: denied.update(status=status)))
        self.assertTrue(denied["status"].startswith("401"))
        self.assertEqual(json.loads(response.decode())["error"], "unauthorized")

        limited_app = create_app(
            self.store, "limit-secret", media_asset_store=self.media_assets,
            authenticated_actor="human:saqlain", media_asset_max_bytes=64,
        )
        limited = {}
        environ["HTTP_AUTHORIZATION"] = "Bearer limit-secret"
        environ["wsgi.input"] = io.BytesIO(raw)
        response = b"".join(limited_app(environ, lambda status, headers: limited.update(status=status)))
        self.assertTrue(limited["status"].startswith("413"))
        self.assertEqual(json.loads(response.decode())["error"], "media_upload_too_large")

    def test_raw_streaming_media_upload_rejects_truncated_body(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * 64
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST", "PATH_INFO": "/media/assets",
            "CONTENT_LENGTH": str(len(raw)), "CONTENT_TYPE": "image/png",
            "HTTP_X_FILENAME": "short.png", "HTTP_AUTHORIZATION": "Bearer test-secret",
            "wsgi.input": io.BytesIO(raw[:12]),
        })
        captured = {}
        body = b"".join(self.app(environ, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("400"))
        self.assertEqual(json.loads(body.decode())["error"], "invalid_media_upload")
        self.assertEqual(self.media_assets.list_assets("human:saqlain"), [])


    def test_private_image_preview_returns_bytes_with_safe_headers(self):
        image = b"\x89PNG\r\n\x1a\n" + b"preview-fixture"
        asset = self.media_assets.save_base64(
            "human:saqlain", "generated preview.png", "image/png",
            base64.b64encode(image).decode("ascii"),
        )
        response, raw = self.request_raw(
            "GET", f"/media/assets/{asset['id']}/preview"
        )
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(response["headers"]["Content-Type"], "image/png")
        self.assertEqual(response["headers"]["Cache-Control"], "private, no-store")
        self.assertEqual(response["headers"]["X-Content-Type-Options"], "nosniff")
        self.assertEqual(raw, image)

    def test_private_image_preview_rejects_missing_non_image_and_unauthenticated_assets(self):
        audio = self.media_assets.save_base64(
            "human:saqlain", "voice.wav", "audio/wav",
            base64.b64encode(b"RIFF....WAVE").decode("ascii"),
        )
        response, _ = self.request_raw(
            "GET", f"/media/assets/{audio['id']}/preview"
        )
        self.assertTrue(response["status"].startswith("415"))
        response, _ = self.request_raw(
            "GET", "/media/assets/11111111-1111-4111-8111-111111111111/preview"
        )
        self.assertTrue(response["status"].startswith("404"))
        response, _ = self.request_raw(
            "GET", f"/media/assets/{audio['id']}/preview", token="wrong-token"
        )
        self.assertTrue(response["status"].startswith("401"))

    def test_private_image_preview_rejects_images_over_five_megabytes(self):
        image = b"\x89PNG\r\n\x1a\n" + b"x" * 5_000_001
        asset = self.media_assets.save_stream(
            "human:saqlain", "large.png", "image/png", io.BytesIO(image),
            content_length=len(image),
        )
        response, _ = self.request_raw(
            "GET", f"/media/assets/{asset['id']}/preview"
        )
        self.assertTrue(response["status"].startswith("413"))

    def test_media_asset_listing_returns_safe_owner_scoped_metadata(self):
        asset = self.media_assets.save_base64(
            "human:saqlain", "photo.png", "image/png",
            base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode(),
        )
        self.media_assets.save_base64(
            "user:other", "private.png", "image/png",
            base64.b64encode(b"\x89PNG\r\n\x1a\nprivate").decode(),
        )
        response, body = self.request("GET", "/media/assets")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(len(body["assets"]), 1)
        self.assertEqual(body["assets"][0]["id"], asset["id"])
        self.assertNotIn("owner_id", body["assets"][0])
        self.assertNotIn("content_base64", body["assets"][0])

    def test_storyboard_api_rejects_media_asset_ids_from_other_owners(self):
        raw = b"\x89PNG\r\n\x1a\nimage"
        owned = self.media_assets.save_base64(
            "human:saqlain", "owned.png", "image/png", base64.b64encode(raw).decode(),
        )
        other = self.media_assets.save_base64(
            "user:other", "private.png", "image/png", base64.b64encode(raw).decode(),
        )
        scenes = [{"narration": "", "visual_prompt": "Use uploaded image",
                   "duration_seconds": 3, "asset_ids": [owned["id"]]}]
        response, created = self.request("POST", "/video/projects", {
            "title": "Owned asset", "aspect_ratio": "9:16", "scenes": scenes,
        })
        self.assertTrue(response["status"].startswith("201"))
        project_id = created["project"]["id"]

        other_app = create_app(
            self.store, "other-secret", video_project_store=self.video_projects,
            media_asset_store=self.media_assets, authenticated_actor="user:other",
        )
        payload = {"title": "Stolen reference", "aspect_ratio": "9:16", "scenes": [
            {"narration": "", "visual_prompt": "Do not attach another owner's file",
             "duration_seconds": 3, "asset_ids": [owned["id"]]}
        ]}
        body = json.dumps(payload).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST", "PATH_INFO": "/video/projects",
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": "Bearer other-secret", "wsgi.input": io.BytesIO(body),
        })
        denied = {}
        response_body = b"".join(other_app(environ, lambda status, headers: denied.update(status=status)))
        self.assertTrue(denied["status"].startswith("404"))
        self.assertEqual(json.loads(response_body.decode())["error"], "media_asset_not_found_or_not_owned")

        invalid_scenes = [{"narration": "", "visual_prompt": "Other owner's asset",
                           "duration_seconds": 3, "asset_ids": [other["id"]]}]
        response, rejected = self.request("PUT", f"/video/projects/{project_id}", {
            "title": "Owned asset", "aspect_ratio": "9:16", "scenes": invalid_scenes,
        })
        self.assertTrue(response["status"].startswith("404"))
        self.assertEqual(rejected["error"], "media_asset_not_found_or_not_owned")

    def test_media_analysis_api_routes_image_audio_and_video_to_local_service(self):
        class StubPerception(PerceptionService):
            def __init__(self, assets):
                super().__init__(assets, ProviderRouter([]))
                self.calls = []
            def analyze_image(self, owner_id, asset_id, prompt, **kwargs):
                self.calls.append(("image", prompt))
                return PerceptionResult("stub-local", "vision-test", "A red bicycle.")
            def analyze_audio(self, owner_id, asset_id, prompt, *, transcribe=True, **kwargs):
                self.calls.append(("audio", transcribe, prompt))
                return PerceptionResult(
                    "stub-local", "audio-test",
                    "Spoken words" if transcribe else "A dog barking.",
                    transcript="Spoken words" if transcribe else None,
                )
            def analyze_video(self, owner_id, asset_id, prompt, **kwargs):
                self.calls.append(("video", prompt))
                return PerceptionResult("stub-local", "omni-test", "A person walks through a park.")

        image = self.media_assets.save_base64(
            "human:saqlain", "scene.png", "image/png",
            base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode(),
        )
        audio = self.media_assets.save_base64(
            "human:saqlain", "speech.wav", "audio/wav",
            base64.b64encode(b"RIFF0000WAVEaudio-data").decode(),
        )
        video = self.media_assets.save_base64(
            "human:saqlain", "clip.mp4", "video/mp4",
            base64.b64encode(b"\x00\x00\x00\x18ftypisomvideo-data").decode(),
        )
        service = StubPerception(self.media_assets)
        app = create_app(
            self.store, "perception-secret", authenticated_actor="human:saqlain",
            media_asset_store=self.media_assets, perception_service=service,
        )

        def call(path, payload, token="perception-secret", target_app=app):
            body = json.dumps(payload).encode()
            environ = {}
            setup_testing_defaults(environ)
            environ.update({
                "REQUEST_METHOD": "POST", "PATH_INFO": path,
                "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
                "HTTP_AUTHORIZATION": "Bearer " + token, "wsgi.input": io.BytesIO(body),
            })
            captured = {}
            raw = b"".join(target_app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, result = call(f"/media/assets/{image['id']}/analyze", {"prompt": "What is shown?"})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(result["analysis"], "A red bicycle.")
        status, result = call(f"/media/assets/{audio['id']}/analyze", {"mode": "understand"})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(result["analysis"], "A dog barking.")
        self.assertIsNone(result["transcript"])
        status, result = call(f"/media/assets/{video['id']}/analyze", {})
        self.assertTrue(status.startswith("200"))
        self.assertIn("park", result["analysis"])
        self.assertEqual([entry[0] for entry in service.calls], ["image", "audio", "video"])
        self.assertFalse(service.calls[1][1])

        other_app = create_app(
            self.store, "other-secret", authenticated_actor="user:other",
            media_asset_store=self.media_assets, perception_service=service,
        )
        status, denied = call(f"/media/assets/{image['id']}/analyze", {}, "other-secret", other_app)
        self.assertTrue(status.startswith("404"))
        self.assertEqual(denied["error"], "media_asset_not_found_or_not_owned")

    def test_media_analysis_api_fails_closed_without_configured_service(self):
        image = self.media_assets.save_base64(
            "human:saqlain", "scene.png", "image/png",
            base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode(),
        )
        status, body = self.request("POST", f"/media/assets/{image['id']}/analyze", {})
        self.assertTrue(status["status"].startswith("503"))
        self.assertEqual(body["error"], "perception_service_unavailable")

    def test_voicebox_voice_discovery_endpoints_are_authenticated_and_injected(self):
        class FakeVoicebox:
            def list_profiles(self):
                return [{"id": "p1", "name": "Narrator", "selection_value": "Narrator"}]
            def list_preset_voices(self, engine):
                return [{"id": "v1", "name": "Preset", "selection_value": "v1", "engine": engine}]

        app = create_app(self.store, "secret", voicebox_client=FakeVoicebox())
        def call(path, token="secret"):
            environ = {}
            setup_testing_defaults(environ)
            environ.update({"REQUEST_METHOD": "GET", "PATH_INFO": path,
                            "HTTP_AUTHORIZATION": "Bearer " + token if token else "",
                            "CONTENT_LENGTH": "0", "wsgi.input": io.BytesIO(b"")})
            captured = {}
            raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, profiles = call("/video/voices/profiles")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(profiles["profiles"][0]["name"], "Narrator")
        status, presets = call("/video/voices/presets/kokoro")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(presets["voices"][0]["engine"], "kokoro")
        status, denied = call("/video/voices/profiles", token="")
        self.assertTrue(status.startswith("401"))
        unavailable_response, unavailable = self.request("GET", "/video/voices/profiles")
        self.assertTrue(unavailable_response["status"].startswith("503"))
        self.assertEqual(unavailable["error"], "voicebox_unavailable")


    def test_video_project_api_saves_scene_voice_and_enforces_owner_scope(self):
        scenes = [{"narration": "Hello", "visual_prompt": "A warm sunrise", "duration_seconds": 4,
                   "voice_profile": "Hindi Narrator", "language": "hi-IN", "speech_speed": 1.1}]
        response, created = self.request("POST", "/video/projects",
                                         {"title": "Story", "aspect_ratio": "9:16", "scenes": scenes})
        self.assertTrue(response["status"].startswith("201"))
        project_id = created["project"]["id"]
        self.assertEqual(created["project"]["scenes"][0]["voice_profile"], "Hindi Narrator")
        changed = [{"narration": "Hello again", "visual_prompt": "A sunrise", "duration_seconds": 5,
                    "voice_profile": "Character Voice", "language": "hi-IN", "speech_speed": 0.9}]
        response, updated = self.request("PUT", f"/video/projects/{project_id}",
                                         {"title": "Story updated", "aspect_ratio": "9:16", "scenes": changed})
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(updated["project"]["scenes"][0]["voice_profile"], "Character Voice")
        response, listed = self.request("GET", "/video/projects")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(listed["projects"][0]["title"], "Story updated")

        other = create_app(self.store, "other-secret", video_project_store=self.video_projects,
                           authenticated_actor="user:bob")
        env = {}
        setup_testing_defaults(env)
        env.update({"REQUEST_METHOD":"GET","PATH_INFO":f"/video/projects/{project_id}",
                    "CONTENT_LENGTH":"0","HTTP_AUTHORIZATION":"Bearer other-secret",
                    "wsgi.input":io.BytesIO(b"")})
        captured = {}
        raw = b"".join(other(env, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("404"))
        self.assertEqual(json.loads(raw.decode())["error"], "not_found")


    def test_video_render_enqueue_uses_reserved_worker_adapter_without_agent_stub(self):
        project = self.video_projects.create("human:saqlain", "Render me", "9:16",
                                             [{"narration": "", "visual_prompt": "Sunrise"}])
        response, queued = self.request("POST", f"/video/projects/{project['id']}/render",
                                        {"budget":{"preset":"draft","width":720,"height":1280,"fps":24}})
        self.assertTrue(response["status"].startswith("202"))
        self.assertEqual(queued["job"]["status"], "queued")
        self.assertEqual(queued["job"]["agent_id"], "video-renderer")
        stored = self.queue.get(queued["job"]["id"], owner_id="human:saqlain")
        self.assertEqual(stored["payload"]["project_id"], project["id"])
        self.assertNotIn("owner_id", queued["job"])



    def test_storyboard_image_generation_api_is_opt_in_and_owner_scoped(self):
        project = self.video_projects.create(
            "human:saqlain", "Generate an image", "9:16",
            [{"narration": "", "visual_prompt": "A tiny orange cat in a garden"}],
        )
        with patch.dict(os.environ, {"SAQLAIN_IMAGE_ENABLED": "0"}):
            response, disabled = self.request(
                "POST", f"/video/projects/{project['id']}/scenes/1/image", {}
            )
        self.assertTrue(response["status"].startswith("503"))
        self.assertEqual(disabled["error"], "image_generation_not_configured")
        with patch.dict(os.environ, {"SAQLAIN_IMAGE_ENABLED": "1"}):
            response, queued = self.request(
                "POST", f"/video/projects/{project['id']}/scenes/1/image",
                {"prompt_override": "A cinematic orange cat", "negative_prompt": "blurry"},
            )
        self.assertTrue(response["status"].startswith("202"))
        self.assertEqual(queued["job"]["agent_id"], "storyboard-image-generator")
        stored = self.queue.get(queued["job"]["id"], owner_id="human:saqlain")
        self.assertEqual(stored["payload"]["prompt_override"], "A cinematic orange cat")
        response, hidden = self.request(
            "POST", f"/video/projects/{project['id']}/scenes/1/image", {},
            token="wrong-token",
        )
        self.assertTrue(response["status"].startswith("401"))


    def test_private_video_preview_streams_full_file_and_byte_ranges(self):
        content = b"\x00\x00\x00\x18ftypisom" + b"video-preview-fixture" * 20
        output = self.outputs.save(
            "human:saqlain", "project-1", "preview.mp4", "video/mp4", content
        )
        response, raw = self.request_raw(
            "GET", f"/video/outputs/{output['id']}/preview"
        )
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(response["headers"]["Content-Type"], "video/mp4")
        self.assertEqual(response["headers"]["Accept-Ranges"], "bytes")
        self.assertIn("inline", response["headers"]["Content-Disposition"])
        self.assertEqual(raw, content)

        response, raw = self.request_raw(
            "GET", f"/video/outputs/{output['id']}/preview",
            range_header="bytes=4-11",
        )
        self.assertTrue(response["status"].startswith("206"))
        self.assertEqual(response["headers"]["Content-Range"], f"bytes 4-11/{len(content)}")
        self.assertEqual(raw, content[4:12])

        response, raw = self.request_raw(
            "GET", f"/video/outputs/{output['id']}/preview",
            range_header="bytes=-5",
        )
        self.assertTrue(response["status"].startswith("206"))
        self.assertEqual(raw, content[-5:])

    def test_private_video_preview_rejects_invalid_ranges_and_other_owners(self):
        content = b"\x00\x00\x00\x18ftypisom" + b"video-preview-fixture"
        output = self.outputs.save(
            "human:saqlain", "project-1", "preview.mp4", "video/mp4", content
        )
        response, _ = self.request_raw(
            "GET", f"/video/outputs/{output['id']}/preview",
            range_header="bytes=999999-",
        )
        self.assertTrue(response["status"].startswith("416"))
        self.assertEqual(response["headers"]["Content-Range"], f"bytes */{len(content)}")
        response, _ = self.request_raw(
            "GET", f"/video/outputs/{output['id']}/preview", token="wrong-token"
        )
        self.assertTrue(response["status"].startswith("401"))

    def test_job_status_and_render_output_listing_are_owner_scoped(self):
        job = self.queue.enqueue("task-1", "video-renderer", {"private":"payload"},
                                 owner_id="human:saqlain")
        claimed = self.queue.claim_next("result-worker", owner_id="human:saqlain")
        self.assertEqual(claimed["id"], job["id"])
        self.queue.finish(job["id"], "result-worker", True, result={"summary": "render complete"})
        response, body = self.request("GET", f"/jobs/{job['id']}")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["job"]["status"], "completed")
        self.assertEqual(body["job"]["result"], {"summary": "render complete"})
        self.assertNotIn("payload", body["job"])

        other_app = create_app(
            self.store, "other-secret", authenticated_actor="user:other",
            job_queue=self.queue,
        )
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "GET", "PATH_INFO": f"/jobs/{job['id']}",
            "CONTENT_LENGTH": "0", "HTTP_AUTHORIZATION": "Bearer other-secret",
            "wsgi.input": io.BytesIO(b""),
        })
        denied = {}
        denied_body = b"".join(other_app(environ, lambda status, headers: denied.update(status=status)))
        self.assertTrue(denied["status"].startswith("404"))
        self.assertIn(b"not_found", denied_body)

        response, outputs = self.request("GET", "/video/outputs")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(outputs["outputs"], [])

    def test_health_requires_auth(self):
        response, body = self.request(token="")
        self.assertTrue(response["status"].startswith("401"))
        self.assertFalse(body["ok"])

    def test_health(self):
        response, body = self.request()
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["service"], "workspace")

    def test_worker_health_endpoint(self):
        response, body = self.request("GET", "/worker/health")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["worker"]["state"], "idle")
        self.assertFalse(body["worker"]["stop_requested"])

    def test_queue_summary_endpoint_redacts_payload(self):
        job = self.queue.enqueue("task-safe", "research", {"secret_prompt": "do not expose"}, owner_id="human:saqlain")
        response, body = self.request("GET", "/jobs/summary")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["queue"]["counts"]["queued"], 1)
        self.assertEqual(body["queue"]["total"], 1)
        self.assertEqual(body["queue"]["recent"][0]["id"], job["id"])
        self.assertNotIn("payload", body["queue"]["recent"][0])
        self.assertNotIn("secret_prompt", json.dumps(body))

    def test_job_monitoring_is_scoped_to_authenticated_actor(self):
        authenticator = TokenAuthenticator({
            "a" * 40: Actor("user:alice"),
            "b" * 40: Actor("user:bob"),
        })
        app = create_app(self.store, "unused-legacy-token", self.approvals, self.agents,
                         job_queue=self.queue, token_authenticator=authenticator)
        self.queue.enqueue("task-alice", "research", {}, owner_id="user:alice")
        self.queue.enqueue("task-bob", "coding", {}, owner_id="user:bob")

        def call(token):
            environ = {}
            setup_testing_defaults(environ)
            environ.update({"REQUEST_METHOD": "GET", "PATH_INFO": "/jobs/summary",
                            "HTTP_AUTHORIZATION": "Bearer " + token,
                            "CONTENT_LENGTH": "0", "wsgi.input": io.BytesIO(b"")})
            captured = {}
            raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, alice = call("a" * 40)
        self.assertTrue(status.startswith("200"))
        self.assertEqual(alice["queue"]["total"], 1)
        self.assertEqual(alice["queue"]["recent"][0]["task_id"], "task-alice")

        status, bob = call("b" * 40)
        self.assertTrue(status.startswith("200"))
        self.assertEqual(bob["queue"]["total"], 1)
        self.assertEqual(bob["queue"]["recent"][0]["task_id"], "task-bob")

    def test_monitoring_endpoints_require_auth(self):
        response, _ = self.request("GET", "/jobs/summary", token="")
        self.assertTrue(response["status"].startswith("401"))
        response, _ = self.request("GET", "/worker/health", token="")
        self.assertTrue(response["status"].startswith("401"))

    def test_create_and_list_task(self):
        response, created = self.request("POST", "/tasks", {"title": "Research"})
        self.assertTrue(response["status"].startswith("201"))
        task_id = created["task"]["id"]
        response, listed = self.request("GET", "/tasks")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(listed["tasks"][0]["id"], task_id)

    def test_get_and_update_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Build UI"})
        task_id = created["task"]["id"]
        response, got = self.request("GET", f"/tasks/{task_id}")
        self.assertTrue(response["status"].startswith("200"))
        response, updated = self.request("PATCH", f"/tasks/{task_id}/status", {"status": "running"})
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(updated["task"]["status"], "running")

    def test_invalid_task_status(self):
        _, created = self.request("POST", "/tasks", {"title": "Build UI"})
        task_id = created["task"]["id"]
        response, _ = self.request("PATCH", f"/tasks/{task_id}/status", {"status": "execute"})
        self.assertTrue(response["status"].startswith("400"))

    def test_missing_task(self):
        response, _ = self.request("GET", "/tasks/00000000-0000-0000-0000-000000000000")
        self.assertTrue(response["status"].startswith("404"))

    def test_human_approval_decision_uses_server_identity(self):
        approval = self.approvals.create("publish_video", "Publish export", "agent:video", owner_id="human:saqlain")
        response, body = self.request("POST", f"/approvals/{approval['id']}/decision",
                                      {"decision": "approved", "decided_by": "attacker"})
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["approval"]["decided_by"], "human:saqlain")

    def test_multi_actor_token_maps_approval_to_server_identity(self):
        authenticator = TokenAuthenticator({
            "a" * 40: Actor("user:alice"),
            "b" * 40: Actor("user:bob"),
        })
        app = create_app(self.store, "unused-legacy-token", self.approvals,
                         authenticated_actor="fallback", token_authenticator=authenticator)
        approval = self.approvals.create("publish_video", "Publish export", "agent:video", owner_id="user:bob")
        body = json.dumps({"decision": "approved"}).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST",
            "PATH_INFO": f"/approvals/{approval['id']}/decision",
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": "Bearer " + "b" * 40,
            "wsgi.input": io.BytesIO(body),
        })
        captured = {}
        result = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("200"))
        self.assertEqual(json.loads(result)["approval"]["decided_by"], "user:bob")

    def test_task_records_are_isolated_between_authenticated_actors(self):
        authenticator = TokenAuthenticator({
            "a" * 40: Actor("user:alice"),
            "b" * 40: Actor("user:bob"),
        })
        app = create_app(self.store, "unused-legacy-token", self.approvals,
                         authenticated_actor="fallback", token_authenticator=authenticator)

        def call(token, method, path, payload=None):
            body = b"" if payload is None else json.dumps(payload).encode()
            environ = {}
            setup_testing_defaults(environ)
            environ.update({
                "REQUEST_METHOD": method, "PATH_INFO": path,
                "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
                "HTTP_AUTHORIZATION": "Bearer " + token,
                "wsgi.input": io.BytesIO(body),
            })
            captured = {}
            raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, created = call("a" * 40, "POST", "/tasks", {"title": "Alice private task"})
        self.assertTrue(status.startswith("201"))
        task_id = created["task"]["id"]

        status, alice_list = call("a" * 40, "GET", "/tasks")
        self.assertTrue(status.startswith("200"))
        self.assertEqual([row["id"] for row in alice_list["tasks"]], [task_id])

        status, bob_list = call("b" * 40, "GET", "/tasks")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(bob_list["tasks"], [])

        status, bob_get = call("b" * 40, "GET", f"/tasks/{task_id}")
        self.assertTrue(status.startswith("404"))
        self.assertEqual(bob_get["error"], "not_found")

        status, bob_update = call("b" * 40, "PATCH", f"/tasks/{task_id}/status",
                                  {"status": "completed"})
        self.assertTrue(status.startswith("404"))
        self.assertEqual(bob_update["error"], "not_found")

        status, alice_get = call("a" * 40, "GET", f"/tasks/{task_id}")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(alice_get["task"]["status"], "queued")

    def test_approval_api_isolates_listing_and_decisions_by_actor(self):
        authenticator = TokenAuthenticator({
            "a" * 40: Actor("user:alice"),
            "b" * 40: Actor("user:bob"),
        })
        app = create_app(self.store, "unused-legacy-token", self.approvals,
                         authenticated_actor="fallback", token_authenticator=authenticator)

        def call(token, method, path, payload=None):
            body = b"" if payload is None else json.dumps(payload).encode()
            environ = {}
            setup_testing_defaults(environ)
            environ.update({
                "REQUEST_METHOD": method, "PATH_INFO": path,
                "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
                "HTTP_AUTHORIZATION": "Bearer " + token,
                "wsgi.input": io.BytesIO(body),
            })
            captured = {}
            raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, created = call("a" * 40, "POST", "/approvals",
                               {"action": "publish", "summary": "Alice publish request"})
        self.assertTrue(status.startswith("201"))
        approval_id = created["approval"]["id"]
        self.assertEqual(created["approval"]["owner_id"], "user:alice")

        status, alice_rows = call("a" * 40, "GET", "/approvals/pending")
        self.assertTrue(status.startswith("200"))
        self.assertEqual([row["id"] for row in alice_rows["approvals"]], [approval_id])

        status, bob_rows = call("b" * 40, "GET", "/approvals/pending")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(bob_rows["approvals"], [])

        status, bob_decision = call("b" * 40, "POST", f"/approvals/{approval_id}/decision",
                                    {"decision": "approved"})
        self.assertTrue(status.startswith("404"))
        self.assertEqual(bob_decision["error"], "not_found")

        status, alice_decision = call("a" * 40, "POST", f"/approvals/{approval_id}/decision",
                                      {"decision": "approved"})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(alice_decision["approval"]["decided_by"], "user:alice")

    def test_approval_decision_requires_auth(self):
        approval = self.approvals.create("publish_video", "Publish export", "agent:video", owner_id="human:saqlain")
        response, _ = self.request("POST", f"/approvals/{approval['id']}/decision",
                                   {"decision": "approved"}, token="")
        self.assertTrue(response["status"].startswith("401"))
        self.assertEqual(self.approvals.list_pending()[0]["id"], approval["id"])

    def test_invalid_approval_decision_is_conflict(self):
        approval = self.approvals.create("publish_video", "Publish export", "agent:video", owner_id="human:saqlain")
        response, _ = self.request("POST", f"/approvals/{approval['id']}/decision",
                                   {"decision": "execute"})
        self.assertTrue(response["status"].startswith("409"))

    def test_agent_api_isolates_registry_by_authenticated_actor(self):
        authenticator = TokenAuthenticator({
            "a" * 40: Actor("user:alice"),
            "b" * 40: Actor("user:bob"),
        })
        app = create_app(self.store, "unused-legacy-token", self.approvals, self.agents,
                         token_authenticator=authenticator)

        def call(token, method, path, payload=None):
            body = b"" if payload is None else json.dumps(payload).encode()
            environ = {}
            setup_testing_defaults(environ)
            environ.update({"REQUEST_METHOD": method, "PATH_INFO": path,
                            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
                            "HTTP_AUTHORIZATION": "Bearer " + token, "wsgi.input": io.BytesIO(body)})
            captured = {}
            raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        status, created = call("a" * 40, "POST", "/agents",
                               {"agent_id": "research", "name": "Alice Research", "role": "Research"})
        self.assertTrue(status.startswith("201"))
        self.assertEqual(created["agent"]["owner_id"], "user:alice")

        status, alice = call("a" * 40, "GET", "/agents")
        self.assertTrue(status.startswith("200"))
        self.assertEqual([row["id"] for row in alice["agents"]], ["research"])

        status, bob = call("b" * 40, "GET", "/agents")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(bob["agents"], [])

        status, assignment = call("b" * 40, "POST", "/agents",
                                  {"agent_id": "research", "name": "Duplicate ID", "role": "Research"})
        self.assertTrue(status.startswith("201"))
        self.assertEqual(assignment["agent"]["owner_id"], "user:bob")

    def test_agent_assignment_requires_configured_or_online_agent(self):
        _, created = self.request("POST", "/tasks", {"title": "Research"})
        task_id = created["task"]["id"]
        self.agents.register("research", "Research Agent", "Research", owner_id="human:saqlain")
        response, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "research"})
        self.assertTrue(response["status"].startswith("409"))
        self.agents.update_state("research", "configured")
        response, body = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "research"})
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["task"]["assigned_agent_id"], "research")

    def test_opencode_enqueue_requires_exact_approved_task_and_passes_one_time_token(self):
        _, created = self.request("POST", "/tasks", {"title": "Review repository", "description": "Inspect the source"})
        task_id = created["task"]["id"]
        self.agents.register("opencode", "OpenCode", "Coding agent", "opencode-http", owner_id="human:saqlain")
        self.agents.update_state("opencode", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "opencode"})
        self.assertTrue(assigned["status"].startswith("200"))

        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        wrong = self.approvals.create(
            "execute_task", "Execute a different task with agent opencode",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(wrong["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": wrong["id"]})
        self.assertTrue(denied["status"].startswith("409"))

        exact = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent opencode",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(exact["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": exact["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], exact["id"])

    def test_hermes_enqueue_requires_exact_approved_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Research", "description": "Use the local Hermes agent"})
        task_id = created["task"]["id"]
        self.agents.register("hermes", "Hermes Agent", "General agent", "hermes-cli", owner_id="human:saqlain")
        self.agents.update_state("hermes", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "hermes"})
        self.assertTrue(assigned["status"].startswith("200"))
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent hermes",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(approval["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": approval["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], approval["id"])

    def test_aider_enqueue_requires_exact_approved_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Refactor", "description": "Use Aider"})
        task_id = created["task"]["id"]
        self.agents.register("aider", "Aider", "Coding agent", "aider-cli", owner_id="human:saqlain")
        self.agents.update_state("aider", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "aider"})
        self.assertTrue(assigned["status"].startswith("200"))
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent aider",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(approval["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": approval["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], approval["id"])

    def test_openclaw_enqueue_requires_exact_approved_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Research", "description": "Use OpenClaw"})
        task_id = created["task"]["id"]
        self.agents.register("openclaw", "OpenClaw", "General agent", "openclaw-gateway", owner_id="human:saqlain")
        self.agents.update_state("openclaw", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "openclaw"})
        self.assertTrue(assigned["status"].startswith("200"))
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent openclaw",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(approval["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": approval["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], approval["id"])

    def test_openhands_enqueue_requires_exact_approved_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Code review", "description": "Use OpenHands"})
        task_id = created["task"]["id"]
        self.agents.register("openhands", "OpenHands", "Coding agent", "openhands-cli", owner_id="human:saqlain")
        self.agents.update_state("openhands", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "openhands"})
        self.assertTrue(assigned["status"].startswith("200"))
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent openhands",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(approval["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": approval["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], approval["id"])

    def test_mcp_stdio_agent_enqueue_requires_exact_approval(self):
        _, created = self.request("POST", "/tasks", {"title": "Research", "description": "Use custom MCP agent"})
        task_id = created["task"]["id"]
        self.agents.register("mcp_research", "Research MCP", "Research agent", "mcp-stdio", owner_id="human:saqlain")
        self.agents.update_state("mcp_research", "configured", owner_id="human:saqlain")
        assigned, _ = self.request("PATCH", f"/tasks/{task_id}/assignment", {"agent_id": "mcp_research"})
        self.assertTrue(assigned["status"].startswith("200"))
        denied, _ = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": "missing"})
        self.assertTrue(denied["status"].startswith("409"))
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent mcp_research",
            "human:saqlain", owner_id="human:saqlain",
        )
        self.approvals.decide(approval["id"], "approved", "human:saqlain", owner_id="human:saqlain")
        accepted, body = self.request("POST", f"/tasks/{task_id}/enqueue", {"approval_id": approval["id"]})
        self.assertTrue(accepted["status"].startswith("202"))
        self.assertEqual(body["job"]["payload"]["approval_id"], approval["id"])

    def test_assignment_rejects_unknown_agent(self):
        _, created = self.request("POST", "/tasks", {"title": "Research"})
        response, _ = self.request("PATCH", f"/tasks/{created['task']['id']}/assignment",
                                   {"agent_id": "missing"})
        self.assertTrue(response["status"].startswith("404"))

    def test_rejects_oversized_body(self):
        body = b"x" * 16385
        environ = {}
        setup_testing_defaults(environ)
        environ.update({"REQUEST_METHOD": "POST", "PATH_INFO": "/tasks",
                        "CONTENT_LENGTH": str(len(body)), "HTTP_AUTHORIZATION": "Bearer test-secret",
                        "wsgi.input": io.BytesIO(body)})
        captured = {}
        result = b"".join(self.app(environ, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("413"))
        self.assertIn(b"body_too_large", result)


    def test_video_download_streams_owner_scoped_output(self):
        raw = bytes([0, 0, 0, 24]) + b"ftypisom" + (b"x" * 600000)
        record = self.outputs.save("human:saqlain", "project-1", "finished video.mp4", "video/mp4", raw)
        environ = {}
        setup_testing_defaults(environ)
        environ.update({"REQUEST_METHOD": "GET",
                        "PATH_INFO": f"/video/outputs/{record['id']}/download",
                        "CONTENT_LENGTH": "0", "HTTP_AUTHORIZATION": "Bearer test-secret",
                        "wsgi.input": io.BytesIO(b"")})
        captured = {}
        chunks = self.app(environ, lambda status, headers: captured.update(status=status, headers=dict(headers)))
        self.assertTrue(captured["status"].startswith("200"))
        self.assertEqual(captured["headers"]["Content-Type"], "video/mp4")
        self.assertEqual(captured["headers"]["Content-Length"], str(len(raw)))
        self.assertIn("filename*=UTF-8''finished%20video.mp4", captured["headers"]["Content-Disposition"])
        self.assertNotIsInstance(chunks, (bytes, list))
        first = next(chunks)
        self.assertLessEqual(len(first), 256 * 1024)
        self.assertEqual(first + b"".join(chunks), raw)

    def test_video_download_hides_other_owners_and_missing_outputs(self):
        record = self.outputs.save("user:alice", "project-1", "private.mp4", "video/mp4",
                                   bytes([0, 0, 0, 24]) + b"ftypisom")
        authenticator = TokenAuthenticator({"a" * 40: Actor("user:alice"),
                                             "b" * 40: Actor("user:bob")})
        app = create_app(self.store, "unused", token_authenticator=authenticator,
                         render_output_store=self.outputs)

        def call(token, output_id):
            environ = {}
            setup_testing_defaults(environ)
            environ.update({"REQUEST_METHOD": "GET",
                            "PATH_INFO": f"/video/outputs/{output_id}/download",
                            "CONTENT_LENGTH": "0", "HTTP_AUTHORIZATION": "Bearer " + token,
                            "wsgi.input": io.BytesIO(b"")})
            captured = {}
            body = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
            return captured["status"], body

        status, body = call("b" * 40, record["id"])
        self.assertTrue(status.startswith("404"))
        self.assertIn(b"not_found", body)
        status, body = call("a" * 40, "00000000-0000-0000-0000-000000000000")
        self.assertTrue(status.startswith("404"))

    def test_video_download_requires_authentication(self):
        record = self.outputs.save("human:saqlain", "project-1", "private.mp4", "video/mp4",
                                   bytes([0, 0, 0, 24]) + b"ftypisom")
        response, body = self.request("GET", f"/video/outputs/{record['id']}/download", token="")
        self.assertTrue(response["status"].startswith("401"))
        self.assertIn("unauthorized", body["error"])

    def test_video_download_fails_before_headers_on_corrupt_output(self):
        record = self.outputs.save("human:saqlain", "project-1", "private.mp4", "video/mp4",
                                   bytes([0, 0, 0, 24]) + b"ftypisom")
        path = self.outputs._path("human:saqlain", record["id"], ".mp4")
        path.write_bytes(b"corrupt")
        environ = {}
        setup_testing_defaults(environ)
        environ.update({"REQUEST_METHOD": "GET",
                        "PATH_INFO": f"/video/outputs/{record['id']}/download",
                        "CONTENT_LENGTH": "0", "HTTP_AUTHORIZATION": "Bearer test-secret",
                        "wsgi.input": io.BytesIO(b"")})
        captured = {}
        body = b"".join(self.app(environ, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("500"))
        self.assertIn(b"video_output_unavailable", body)



    def test_moss_voice_profile_rest_upload_list_delete_and_owner_guards(self):
        assets = MediaAssetStore(Path(self.temp_dir.name) / "voice-assets")
        voices = VoiceLibraryStore(Path(self.temp_dir.name) / "voices.json", assets)
        app = create_app(
            self.store, "voice-secret", authenticated_actor="human:saqlain",
            video_project_store=self.video_projects,
            media_asset_store=assets, voice_library_store=voices,
        )

        def call(method, path, payload=None, token="voice-secret"):
            body = b"" if payload is None else json.dumps(payload).encode()
            env = {}
            setup_testing_defaults(env)
            env.update({
                "REQUEST_METHOD": method, "PATH_INFO": path,
                "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
                "HTTP_AUTHORIZATION": "Bearer " + token if token else "",
                "wsgi.input": io.BytesIO(body),
            })
            captured = {}
            raw = b"".join(app(env, lambda status, headers: captured.update(status=status)))
            return captured["status"], json.loads(raw.decode())

        sample = b"RIFF0000WAVEvoice-reference"
        status, created = call("POST", "/video/voices/profiles", {
            "name": "Hindi Narrator",
            "filename": "narrator.wav",
            "mime_type": "audio/wav",
            "content_base64": base64.b64encode(sample).decode(),
            "reference_transcript": "Namaste, this is my reference voice.",
            "language": "hi-IN",
            "instructions": "Warm documentary narration",
        })
        self.assertTrue(status.startswith("201"))
        profile = created["profile"]
        self.assertEqual(profile["source"], "moss")
        self.assertEqual(profile["selection_value"], profile["id"])

        status, listed = call("GET", "/video/voices/profiles")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(listed["profiles"][0]["id"], profile["id"])

        project = self.video_projects.create("human:saqlain", "Using voice", "9:16", [{
            "narration": "Namaste", "duration_seconds": 3, "voice_profile": profile["id"],
        }])
        status, blocked = call("DELETE", "/video/voices/profiles/" + profile["id"])
        self.assertTrue(status.startswith("409"))
        self.assertEqual(blocked["error"], "voice_profile_in_use")

        self.video_projects.update("human:saqlain", project["id"], "Using voice", "9:16", [{
            "narration": "Namaste", "duration_seconds": 3, "voice_profile": "default",
        }])
        status, deleted = call("DELETE", "/video/voices/profiles/" + profile["id"])
        self.assertTrue(status.startswith("200"))
        self.assertTrue(deleted["deleted"])
        self.assertEqual(len(assets.list_assets("human:saqlain")), 1)
        bad_status, bad_mime = call("POST", "/video/voices/profiles", {"mime_type": []})
        self.assertTrue(bad_status.startswith("400"))
        self.assertEqual(bad_mime["error"], "invalid_media_mime_type")

        other = create_app(
            self.store, "other-secret", authenticated_actor="user:bob",
            video_project_store=self.video_projects,
            media_asset_store=assets, voice_library_store=voices,
        )
        env = {}
        setup_testing_defaults(env)
        env.update({"REQUEST_METHOD": "GET", "PATH_INFO": "/video/voices/profiles",
                    "CONTENT_LENGTH": "0", "HTTP_AUTHORIZATION": "Bearer other-secret",
                    "wsgi.input": io.BytesIO(b"")})
        captured = {}
        raw = b"".join(other(env, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("200"))
        self.assertEqual(json.loads(raw.decode())["profiles"], [])

if __name__ == "__main__":
    unittest.main()
