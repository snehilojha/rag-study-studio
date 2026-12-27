"""OpenRouter provider — OpenAI-compatible endpoint."""

from llm_providers.openai_provider import OpenAIProvider


class OpenRouterProvider(OpenAIProvider):
    """LLM provider backed by OpenRouter (OpenAI-compatible)."""

    def __init__(self, api_key: str, model: str, base_url: str = "https://openrouter.ai/api/v1", max_tokens: int = 4096,
                 thinking: str = "", json_reply: bool = False) -> None:
        """Initialize with OpenRouter API key and model name."""
        super().__init__(api_key=api_key, model=model, base_url=base_url, max_tokens=max_tokens,
                         thinking=thinking, json_reply=json_reply)

    def _thinking_options(self) -> dict:
        """OpenRouter spells the same options differently."""
        return {"max_tokens": self.max_tokens, "extra_body": {"reasoning": {"effort": self.thinking}}}