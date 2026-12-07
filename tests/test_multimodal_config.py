import tempfile
import unittest
from pathlib import Path
from src.multimodal.config import build_local_comfy_image_provider, build_local_ffmpeg_renderer, build_local_provider_router, build_local_tts_provider, build_local_tts_renderer_adapter
from src.multimodal.providers.tts import MossTTSRendererAdapter
from src.video.assets import MediaAssetStore

class LocalProviderConfigTests(unittest.TestCase):
    def test_all_providers_disabled_by_default(self):
        self.assertEqual(build_local_provider_router({}).available(), [])

    def test_enables_only_selected_local_providers(self):
        router = build_local_provider_router({
            "SAQLAIN_OMNI_ENABLED": "true",
            "SAQLAIN_OMNI_BASE_URL": "http://127.0.0.1:8091/v1",
            "SAQLAIN_ASR_ENABLED": "1",
            "SAQLAIN_ASR_BASE_URL": "http://127.0.0.1:8000/v1",
        })
        available = router.available()
        self.assertEqual([item["provider_id"] for item in available], [
            "local-qwen3-omni", "local-openai-compatible-asr"
        ])
        self.assertEqual([item["data_policy"] for item in available], ["local", "local"])


    def test_localai_api_key_is_used_by_vision_asr_and_omni_adapters(self):
        router = build_local_provider_router({
            "LOCALAI_API_KEY": "localai-secret",
            "SAQLAIN_VISION_ENABLED": "1",
            "SAQLAIN_VISION_BASE_URL": "http://localai:8080/v1",
            "SAQLAIN_ASR_ENABLED": "1",
            "SAQLAIN_ASR_BASE_URL": "http://localai:8080/v1",
            "SAQLAIN_OMNI_ENABLED": "1",
            "SAQLAIN_OMNI_BASE_URL": "http://localai:8080/v1",
        })
        self.assertTrue(all(
            item.provider.api_key == "localai-secret"
            for item in router._registrations
        ))

    def test_localai_private_service_can_back_vision_asr_and_omni_adapters(self):
        router = build_local_provider_router({
            "SAQLAIN_VISION_ENABLED": "1",
            "SAQLAIN_VISION_BASE_URL": "http://localai:8080/v1",
            "SAQLAIN_ASR_ENABLED": "1",
            "SAQLAIN_ASR_BASE_URL": "http://localai:8080/v1",
            "SAQLAIN_OMNI_ENABLED": "1",
            "SAQLAIN_OMNI_BASE_URL": "http://localai:8080/v1",
        })
        available = router.available()
        self.assertEqual(len(available), 3)
        self.assertTrue(all(item["data_policy"] == "local" for item in available))

    def test_specialist_vision_has_priority_for_image_requests(self):
        router = build_local_provider_router({
            "SAQLAIN_OMNI_ENABLED": "1",
            "SAQLAIN_VISION_ENABLED": "1",
        })
        available = router.available()
        self.assertEqual(available[0]["provider_id"], "local-openai-compatible-vision")
        self.assertEqual(available[0]["model_id"], "Qwen/Qwen3-VL-8B-Instruct")

    def test_remote_model_endpoint_rejected_even_when_enabled(self):
        with self.assertRaises(ValueError):
            build_local_provider_router({
                "SAQLAIN_OMNI_ENABLED": "1",
                "SAQLAIN_OMNI_BASE_URL": "https://hosted.example/v1",
            })


    def test_moss_tts_factory_is_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = MediaAssetStore(Path(temp) / "assets")
            self.assertIsNone(build_local_tts_provider(assets, {}))
            provider = build_local_tts_provider(assets, {"SAQLAIN_TTS_ENABLED": "1"})
            self.assertEqual(provider.provider_id, "local-moss-tts")
            self.assertEqual(provider.model_id, "OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5")


    def test_moss_tts_can_target_private_localai_when_compatible_model_is_installed(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = MediaAssetStore(Path(temp) / "assets")
            provider = build_local_tts_provider(assets, {
                "SAQLAIN_TTS_ENABLED": "1",
                "SAQLAIN_TTS_BASE_URL": "http://localai:8080",
                "SAQLAIN_TTS_MODEL_ID": "moss-tts-compatible",
                "LOCALAI_API_KEY": "localai-secret",
            })
            self.assertEqual(provider.base_url, "http://localai:8080")
            self.assertEqual(provider.model_id, "moss-tts-compatible")
            self.assertEqual(provider.api_key, "localai-secret")

    def test_renderer_factory_binds_owner_and_hindi_language(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = MediaAssetStore(Path(temp) / "assets")
            adapter = build_local_tts_renderer_adapter(
                assets, "owner:a",
                {"SAQLAIN_TTS_ENABLED": "1", "SAQLAIN_TTS_DEFAULT_LANGUAGE": "Hindi",
                 "VOICE_LIBRARY_PATH": str(Path(temp) / "voices.json")},
            )
            self.assertIsInstance(adapter, MossTTSRendererAdapter)
            self.assertEqual(adapter.owner_id, "owner:a")
            self.assertEqual(adapter.default_language, "Hindi")
            self.assertEqual(adapter.voice_library.path, Path(temp) / "voices.json")


    def test_shared_ffmpeg_renderer_resolves_persistent_voice_profiles_per_job_owner(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = MediaAssetStore(Path(temp) / "assets")
            voice_path = Path(temp) / "voice-library.json"
            renderer = build_local_ffmpeg_renderer(
                assets,
                {
                    "SAQLAIN_TTS_ENABLED": "1",
                    "SAQLAIN_TTS_DEFAULT_LANGUAGE": "Hindi",
                    "VOICE_LIBRARY_PATH": str(voice_path),
                },
            )
            self.assertIsInstance(renderer.speech_synthesizer, MossTTSRendererAdapter)
            self.assertIsNone(renderer.speech_synthesizer.owner_id)
            self.assertEqual(renderer.speech_synthesizer.default_language, "Hindi")
            self.assertEqual(renderer.speech_synthesizer.voice_library.path, voice_path)


    def test_comfyui_image_provider_is_disabled_by_default_and_loads_trusted_api_workflow(self):
        with tempfile.TemporaryDirectory() as temp:
            workflow_path = Path(temp) / "workflow.json"
            workflow_path.write_text(
                '{"1":{"class_type":"CLIPTextEncode","inputs":{"text":"hello"}}}',
                encoding="utf-8",
            )
            self.assertIsNone(build_local_comfy_image_provider({}))
            provider = build_local_comfy_image_provider({
                "SAQLAIN_IMAGE_ENABLED": "1",
                "SAQLAIN_IMAGE_WORKFLOW_PATH": str(workflow_path),
                "SAQLAIN_IMAGE_PROMPT_NODE_ID": "1",
                "SAQLAIN_IMAGE_BASE_URL": "http://127.0.0.1:8188",
            })
            self.assertEqual(provider.model_id, "black-forest-labs/FLUX.1-schnell")
            self.assertEqual(provider.prompt_node_id, "1")

    def test_localai_image_provider_is_opt_in_and_uses_private_service(self):
        self.assertIsNone(build_local_comfy_image_provider({}))
        provider = build_local_comfy_image_provider({
            "SAQLAIN_IMAGE_ENABLED": "1",
            "SAQLAIN_IMAGE_PROVIDER": "localai",
            "SAQLAIN_IMAGE_MODEL_ID": "stable-diffusion-3-medium",
            "LOCALAI_API_KEY": "localai-secret",
        })
        self.assertEqual(provider.model_id, "stable-diffusion-3-medium")
        self.assertEqual(provider.base_url, "http://localai:8080")
        self.assertEqual(provider.api_key, "localai-secret")
        with self.assertRaises(ValueError):
            build_local_comfy_image_provider({
                "SAQLAIN_IMAGE_ENABLED": "1",
                "SAQLAIN_IMAGE_PROVIDER": "unsupported",
            })

    def test_comfyui_image_factory_rejects_relative_workflow_path(self):
        with self.assertRaises(ValueError):
            build_local_comfy_image_provider({
                "SAQLAIN_IMAGE_ENABLED": "1",
                "SAQLAIN_IMAGE_WORKFLOW_PATH": "workflow.json",
                "SAQLAIN_IMAGE_PROMPT_NODE_ID": "1",
            })

    def test_invalid_enable_flag_rejected(self):
        with self.assertRaises(ValueError):
            build_local_provider_router({"SAQLAIN_ASR_ENABLED": "sometimes"})

if __name__ == "__main__": unittest.main()
