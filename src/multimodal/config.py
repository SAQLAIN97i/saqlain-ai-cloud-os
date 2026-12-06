"""Explicit opt-in configuration for local open-model inference providers."""
from __future__ import annotations

import os
from collections.abc import Mapping

from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleOmniProvider,
    OpenAICompatibleVisionProvider,
)
from src.multimodal.router import ProviderRegistration, ProviderRouter


def _enabled(env: Mapping[str, str], key: str) -> bool:
    value = env.get(key, "0").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{key} must be a boolean environment value.")


def build_local_provider_router(environ: Mapping[str, str] | None = None) -> ProviderRouter:
    """Build only providers explicitly enabled by deployment environment.

    Every bundled adapter is loopback-only. No hosted endpoint is configured by
    default, and the router does not silently enable a paid provider.
    """
    env = os.environ if environ is None else environ
    registrations = []
    if _enabled(env, "SAQLAIN_OMNI_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleOmniProvider(
                env.get("SAQLAIN_OMNI_MODEL_ID", "Qwen/Qwen3-Omni-30B-A3B-Instruct"),
                base_url=env.get("SAQLAIN_OMNI_BASE_URL", "http://127.0.0.1:8091/v1"),
                api_key=env.get("SAQLAIN_OMNI_API_KEY", "EMPTY"),
                timeout_seconds=int(env.get("SAQLAIN_OMNI_TIMEOUT_SECONDS", "900")),
            ),
            data_policy="local",
            priority=10,
        ))
    if _enabled(env, "SAQLAIN_ASR_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleASRProvider(
                env.get("SAQLAIN_ASR_MODEL_ID", "Qwen/Qwen3-ASR-1.7B"),
                base_url=env.get("SAQLAIN_ASR_BASE_URL", "http://127.0.0.1:8000/v1"),
                api_key=env.get("SAQLAIN_ASR_API_KEY", "EMPTY"),
                timeout_seconds=int(env.get("SAQLAIN_ASR_TIMEOUT_SECONDS", "180")),
            ),
            data_policy="local",
            priority=20,
        ))
    if _enabled(env, "SAQLAIN_VISION_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleVisionProvider(
                env.get("SAQLAIN_VISION_MODEL_ID", "Qwen/Qwen3-VL-8B-Instruct"),
                base_url=env.get("SAQLAIN_VISION_BASE_URL", "http://127.0.0.1:8000/v1"),
                api_key=env.get("SAQLAIN_VISION_API_KEY", "EMPTY"),
                timeout_seconds=int(env.get("SAQLAIN_VISION_TIMEOUT_SECONDS", "120")),
            ),
            data_policy="local",
            priority=30,
        ))
    return ProviderRouter(registrations)
