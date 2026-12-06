"""Provider contract. Concrete adapters must be explicitly configured by the host."""
from typing import Protocol
from src.multimodal.models import Capability, PerceptionRequest, PerceptionResult

class PerceptionProvider(Protocol):
    provider_id: str
    model_id: str
    capabilities: frozenset[Capability]
    def analyze(self, request: PerceptionRequest) -> PerceptionResult:
        """Analyse supplied media. Implementations own transport and timeout policy."""
        ...
