"""Free-tier LLM access: registry, quota-aware routing, structured outputs."""

from .gateway import LLMError, LLMGateway, LLMResponse, NoModelAvailable, SemanticError
from .jsonutil import LLMModel, extract_json, schema_hint
from .registry import ModelSpec, ProviderSpec, Registry, RoleSpec, guess_family


async def free_gateway(settings, run_id: str) -> LLMGateway | None:
    """A gateway over every free model that is configured, or None when no provider is (side jobs outside a run:
    guardrails, chat)."""
    from ..storage import Storage

    storage = Storage(settings.db_path)
    registry = Registry.load(settings.models_file)
    await registry.discover(settings, cache=storage)
    gw = LLMGateway(registry, storage, settings, run_id=run_id)
    if not gw.has_models():
        await gw.aclose()
        storage.close()
        return None
    return gw

__all__ = [
    "LLMError", "LLMGateway", "LLMResponse", "NoModelAvailable", "SemanticError", "LLMModel", "extract_json",
    "schema_hint", "free_gateway", "ModelSpec", "ProviderSpec", "Registry", "RoleSpec", "guess_family",
]
