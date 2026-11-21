"""Any OpenAI-compatible chat endpoint: Ollama, LM Studio, llama-server, OpenRouter, vLLM."""
from __future__ import annotations

import json
from typing import Callable, Iterator

import httpx

from .base import LLMError, LLMResult, Message, Provider, parse_json_loose, without_images


class OpenAICompatProvider(Provider):
    kind = "openai_compat"

    @property
    def max_input_tokens(self) -> int:
        return int(self.settings.get("context", 8192))

    def base_url(self) -> str:
        return (self.settings.get("base_url") or "").rstrip("/")

    def model_name(self) -> str:
        return self.settings.get("model") or "local"

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.settings.get("api_key"):
            headers["Authorization"] = f"Bearer {self.settings['api_key']}"
        return headers

    def _post(self, body: dict, timeout: float) -> dict:
        try:
            r = httpx.post(f"{self.base_url()}/chat/completions", json=body, headers=self._headers(), timeout=timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach {self.base_url()}: {exc}") from exc
        if r.status_code >= 400:
            raise LLMError(f"{self.base_url()} returned {r.status_code}: {r.text[:400]}")
        return r.json()

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 max_tokens: int = 32000) -> LLMResult:
        if not self.base_url():
            raise LLMError("No base URL configured for this provider.")
        ctx = self.max_input_tokens
        body = {
            "model": self.model_name(),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": min(max_tokens, max(1024, ctx // 3)),
        }
        timeout = float(self.settings.get("timeout", 1800))
        formats = []
        if schema:
            formats = [{"type": "json_schema", "json_schema": {"name": "output", "schema": schema, "strict": True}},
                       {"type": "json_object"}, None]
        out = None
        last_error = None
        for fmt in formats or [None]:
            if fmt:
                body["response_format"] = fmt
            else:
                body.pop("response_format", None)
            try:
                out = self._post(body, timeout)
                break
            except LLMError as exc:  # some servers reject response_format variants
                last_error = exc
                if " 400" not in str(exc) and "returned 4" not in str(exc):
                    raise
        if out is None:
            raise last_error or LLMError("No response.")
        try:
            text = out["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise LLMError(f"Unexpected response shape: {str(out)[:300]}") from exc
        data = parse_json_loose(text) if schema else None
        return LLMResult(text=text, data=data, usage=self._usage(out))

    def _usage(self, payload: dict) -> dict:
        usage = payload.get("usage") or {}
        return {**usage, "model": payload.get("model") or self.model_name()} if usage else {}

    def stream(self, system: str, messages: list[Message], *, max_tokens: int = 8000,
               on_usage: Callable[[dict], None] | None = None) -> Iterator[str]:
        if not self.base_url():
            raise LLMError("No base URL configured for this provider.")
        # Local and OpenAI-style models here get no pictures; the text says one was left out.
        messages = without_images(messages)
        body = {
            "model": self.model_name(),
            "messages": [{"role": "system", "content": system}] + [{"role": m.role, "content": m.content}
                                                                   for m in messages],
            "max_tokens": max_tokens,
            "stream": True,
        }
        try:
            with httpx.stream("POST", f"{self.base_url()}/chat/completions", json=body, headers=self._headers(),
                              timeout=float(self.settings.get("timeout", 600))) as r:
                if r.status_code >= 400:
                    r.read()
                    raise LLMError(f"{self.base_url()} returned {r.status_code}: {r.text[:400]}")
                usage = {}
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        continue
                    # Servers that report usage put it in the last chunk, often one without choices.
                    usage = self._usage(chunk) or usage
                    try:
                        delta = chunk["choices"][0].get("delta") or {}
                    except (KeyError, IndexError):
                        continue
                    if delta.get("content"):
                        yield delta["content"]
                if on_usage and usage:
                    on_usage(usage)
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach {self.base_url()}: {exc}") from exc

    def describe(self) -> str:
        return f"OpenAI-compatible ({self.base_url()}, {self.model_name()})"
