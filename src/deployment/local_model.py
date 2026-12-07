"""Register an optional trusted local chat model in MausBot's owner-scoped registry."""
from __future__ import annotations

from collections.abc import Mapping


def register_local_chat_model(registry, owner_id: str, environ: Mapping[str, str]):
    """Register a local model without assuming hosted APIs or a model-specific license."""
    raw_enabled = environ.get("SAQLAIN_LOCAL_MODEL_ENABLED", "0").strip().lower()
    if raw_enabled in {"0", "false", "no", "off", ""}:
        return None
    if raw_enabled not in {"1", "true", "yes", "on"}:
        raise ValueError("SAQLAIN_LOCAL_MODEL_ENABLED must be a boolean environment value.")

    provider = environ.get("SAQLAIN_LOCAL_MODEL_PROVIDER", "llama.cpp").strip()
    if provider not in {"llama.cpp", "LocalAI"}:
        raise ValueError("SAQLAIN_LOCAL_MODEL_PROVIDER must be llama.cpp or LocalAI.")
    default_model_id = "localai-chat" if provider == "LocalAI" else "qwen3-4b-local"
    default_model_name = (
        "gemma-4-e2b-it-qat-q4_0" if provider == "LocalAI"
        else "Qwen/Qwen3-4B-GGUF:Q4_K_M"
    )
    default_endpoint = (
        "http://localai:8080/v1" if provider == "LocalAI"
        else "http://llama:8080/v1"
    )
    default_capabilities = ["general"] if provider == "LocalAI" else ["coding", "general", "reasoning"]
    raw_capabilities = environ.get("SAQLAIN_LOCAL_MODEL_CAPABILITIES", "").strip()
    capabilities = (
        [item.strip() for item in raw_capabilities.split(",") if item.strip()]
        if raw_capabilities else default_capabilities
    )
    model_id = environ.get("SAQLAIN_LOCAL_MODEL_ID", default_model_id).strip()
    model_name = environ.get("SAQLAIN_LOCAL_MODEL_NAME", default_model_name).strip()
    endpoint = environ.get("SAQLAIN_LOCAL_MODEL_ENDPOINT", default_endpoint).strip()
    if not model_id or not model_name or not endpoint:
        raise ValueError("Local model ID, name and endpoint must be configured together.")
    model_license = environ.get("SAQLAIN_LOCAL_MODEL_LICENSE") or (
        "Apache-2.0" if provider == "llama.cpp" else None
    )
    expected = {
        "provider": provider,
        "model_name": model_name,
        "capabilities": capabilities,
        "data_policy": "local",
        "endpoint": endpoint.rstrip("/"),
        "enabled": True,
        "license": model_license,
        "context_window": 4096,
    }
    existing = next(
        (row for row in registry.list_models(owner_id) if row.get("id") == model_id),
        None,
    )
    if existing is not None:
        if any(existing.get(key) != value for key, value in expected.items()):
            raise ValueError(
                "The registered local model differs from current environment settings; "
                "use a new SAQLAIN_LOCAL_MODEL_ID or update the registry deliberately."
            )
        return existing

    return registry.register_model(
        model_id, expected["provider"], model_name, expected["capabilities"],
        owner_id=owner_id, data_policy="local", endpoint=endpoint,
        enabled=True, priority=10, context_window=4096, license=model_license,
    )
