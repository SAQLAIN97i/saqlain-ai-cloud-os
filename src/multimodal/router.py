"""Capability-aware model routing with explicit remote-data consent."""
from dataclasses import dataclass
from typing import Iterable
from src.multimodal.models import PerceptionRequest, PerceptionResult
from src.multimodal.providers.base import PerceptionProvider

@dataclass(frozen=True)
class ProviderRegistration:
    provider: PerceptionProvider
    data_policy: str = "local"
    priority: int = 100
    def __post_init__(self):
        if self.data_policy not in {"local", "remote"}:
            raise ValueError("Provider data_policy must be local or remote.")
        if not isinstance(self.priority, int) or isinstance(self.priority, bool):
            raise ValueError("Provider priority must be an integer.")

class ProviderRouter:
    def __init__(self, registrations: Iterable[ProviderRegistration] = ()):
        self._registrations = list(registrations)
        ids = [r.provider.provider_id for r in self._registrations]
        if len(ids) != len(set(ids)):
            raise ValueError("Provider identifiers must be unique.")
    def available(self):
        return [{"provider_id": r.provider.provider_id, "model_id": r.provider.model_id,
                 "capabilities": sorted(c.value for c in r.provider.capabilities),
                 "data_policy": r.data_policy, "priority": r.priority}
                for r in sorted(self._registrations, key=lambda x: x.priority)]
    def analyze(self, request: PerceptionRequest, *, allow_remote: bool = False) -> PerceptionResult:
        candidates = [r for r in self._registrations
                      if request.required_capabilities.issubset(r.provider.capabilities)
                      and (r.data_policy == "local" or allow_remote)]
        if not candidates:
            required = ", ".join(sorted(c.value for c in request.required_capabilities))
            raise RuntimeError(f"No configured provider supports all required capabilities ({required}). Connect a compatible open model adapter; remote media sharing requires explicit consent.")
        registration = min(candidates, key=lambda r: r.priority)
        result = registration.provider.analyze(request)
        if not isinstance(result, PerceptionResult):
            raise TypeError("Perception provider must return PerceptionResult.")
        if result.provider_id != registration.provider.provider_id:
            raise ValueError("Provider result identity does not match its registration.")
        return result
