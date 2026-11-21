"""Claude through an Anthropic API key."""
from __future__ import annotations

import json
from typing import Callable, Iterator

import anthropic

from .base import LLMError, LLMResult, Message, Provider, parse_json_loose

# Models that accept the server-side refusal fallback in its "default" form.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5"}


def _usage(message) -> dict:
    usage = json.loads(message.usage.to_json()) if message.usage else {}
    return {**usage, "model": message.model} if usage else {}


class AnthropicProvider(Provider):
    kind = "anthropic"

    @property
    def max_input_tokens(self) -> int:
        return int(self.settings.get("context", 900_000))

    def _client(self) -> anthropic.Anthropic:
        key = self.settings.get("api_key")
        if not key:
            raise LLMError("No Anthropic API key configured.")
        return anthropic.Anthropic(api_key=key)

    def _model(self) -> str:
        return self.settings.get("model") or "claude-opus-5-5"

    def _request(self, system: str, messages: list[dict], max_tokens: int, schema: dict | None) -> dict:
        model = self._model()
        output_config: dict = {"effort": self.settings.get("effort") or "high"}
        if schema:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        req = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
            "output_config": output_config,
        }
        if model in FALLBACK_MODELS:
            req["betas"] = ["server-side-fallback-2026-07-01"]
            req["fallbacks"] = "default"
        return req

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 max_tokens: int = 32000) -> LLMResult:
        client = self._client()
        req = self._request(system, [{"role": "user", "content": prompt}], max(max_tokens, 16000), schema)
        try:
            with client.beta.messages.stream(**req) as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMError("The Anthropic API key was rejected.") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Anthropic API rate limit hit. Try again shortly.") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("Could not reach the Anthropic API.") from exc
        if message.stop_reason == "refusal":
            raise LLMError("Claude declined this request.")
        text = "".join(b.text for b in message.content if b.type == "text")
        data = parse_json_loose(text) if schema else None
        return LLMResult(text=text, data=data, usage=_usage(message))

    def stream(self, system: str, messages: list[Message], *, max_tokens: int = 8000,
               on_usage: Callable[[dict], None] | None = None) -> Iterator[str]:
        client = self._client()
        def content(m: Message):
            if not m.images:
                return m.content
            return [*({"type": "image", "source": {"type": "base64", "media_type": i["media_type"], "data": i["data"]}}
                      for i in m.images), {"type": "text", "text": m.content}]
        req = self._request(system, [{"role": m.role, "content": content(m)} for m in messages],
                            max(max_tokens, 16000), None)
        try:
            with client.beta.messages.stream(**req) as stream:
                for text in stream.text_stream:
                    yield text
                final = stream.get_final_message()
                if on_usage:
                    on_usage(_usage(final))
                if final.stop_reason == "refusal":
                    yield "\n\n_(Claude declined to continue this answer.)_"
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("Could not reach the Anthropic API.") from exc

    def describe(self) -> str:
        return f"Anthropic API ({self._model()})"
