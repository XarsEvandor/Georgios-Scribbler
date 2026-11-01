"""LLM providers and per-task routing."""
from __future__ import annotations

import json
import threading

from .anthropic_api import AnthropicProvider
from .base import LLMError, LLMResult, Message, Provider, estimate_tokens, strict_schema
from .claude_cli import ClaudeCLIProvider
from .llama_server import LlamaServerProvider
from .openai_compat import OpenAICompatProvider

PROVIDER_TYPES: dict[str, type[Provider]] = {
    "claude_cli": ClaudeCLIProvider,
    "anthropic": AnthropicProvider,
    "openai_compat": OpenAICompatProvider,
    "llama_server": LlamaServerProvider,
}

__all__ = ["LLMError", "LLMResult", "Message", "Provider", "Registry", "estimate_tokens", "strict_schema",
           "PROVIDER_TYPES"]


class Registry:
    """Builds providers from config and reuses them while their settings are unchanged."""

    def __init__(self, config):
        self.config = config
        self._cache: dict[str, tuple[str, Provider]] = {}
        self._lock = threading.Lock()

    def provider(self, name: str) -> Provider:
        settings = (self.config.get("providers") or {}).get(name)
        if settings is None:
            raise LLMError(f"No provider named {name!r} is configured.")
        cls = PROVIDER_TYPES.get(settings.get("type"))
        if cls is None:
            raise LLMError(f"Unknown provider type {settings.get('type')!r}.")
        fingerprint = json.dumps(settings, sort_keys=True)
        with self._lock:
            cached = self._cache.get(name)
            if cached and cached[0] == fingerprint:
                return cached[1]
            if cached:
                cached[1].close()
            provider = cls(name, settings, self.config.data_dir)
            self._cache[name] = (fingerprint, provider)
            return provider

    def for_task(self, task: str) -> Provider:
        name = (self.config.get("tasks") or {}).get(task)
        if not name:
            raise LLMError(f"No provider assigned to the {task!r} task.")
        return self.provider(name)

    def close(self) -> None:
        with self._lock:
            for _, provider in self._cache.values():
                provider.close()
            self._cache.clear()
