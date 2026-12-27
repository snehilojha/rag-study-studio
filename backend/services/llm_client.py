"""
LLM client orchestration.
Reads provider from env var, selects appropriate Provider implementation.
"""
import json
import logging
import re
from llm_providers.base import LLMClient
from llm_providers.anthropic_provider import AnthropicProvider
from llm_providers.openai_provider import OpenAIProvider
from llm_providers.openrouter_provider import OpenRouterProvider
from llm_providers.ollama_provider import OllamaProvider
from config import settings
from functools import lru_cache

logger = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    """Factory for LLM client. Selects provider from env var."""
    logger.info("LLM provider: %s", settings.LLM_PROVIDER)
    return _build_client(settings.LLM_PROVIDER, settings.LLM_MODEL)


@lru_cache(maxsize=1)
def get_map_client() -> LLMClient:
    """The model that reads whole books for the idea map. Set by MAP_* in .env."""
    provider = settings.MAP_LLM_PROVIDER
    key = f"{provider.upper()}_API_KEY"
    if getattr(settings, key, None) == "":
        raise ValueError(f"The idea map needs {key} in backend/.env.")
    logger.info("Idea map model: %s, %s", provider, settings.MAP_LLM_MODEL)
    options: dict = {"max_tokens": settings.MAP_MAX_TOKENS}
    if provider in ("openai", "openrouter"):
        options |= {"thinking": settings.MAP_THINKING, "json_reply": True}
    return _build_client(provider, settings.MAP_LLM_MODEL, **options)


def _build_client(provider: str, model: str, **options) -> LLMClient:
    if provider == "anthropic":
        return AnthropicProvider(api_key=settings.ANTHROPIC_API_KEY, model=model, **options)
    elif provider == "openai":
        return OpenAIProvider(api_key=settings.OPENAI_API_KEY, model=model, **options)
    elif provider == "openrouter":
        return OpenRouterProvider(api_key=settings.OPENROUTER_API_KEY, model=model, base_url=settings.OPENROUTER_BASE_URL, **options)
    elif provider == "ollama":
        return OllamaProvider(model=model, base_url=settings.OLLAMA_BASE_URL, **options)
    else:
        raise ValueError(f"Unknown LLM provider: {provider}")


_OUTER_FENCE = re.compile(r"\s*```(?:json)?\s*(.*?)\s*```\s*", re.DOTALL)


def parse_json(raw: str) -> dict | list:
    """Parse a JSON reply from the LLM.

    Models sometimes wrap the whole reply in a ``` fence, so that one is removed.
    Fences inside the reply are code blocks in the text and are kept. strict=False
    allows real line breaks inside strings, which models also write sometimes.
    """
    fenced = _OUTER_FENCE.fullmatch(raw)
    return json.loads(fenced.group(1) if fenced else raw.strip(), strict=False)
