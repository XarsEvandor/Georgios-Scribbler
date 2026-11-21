"""Provider interface shared by every LLM backend."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    data: Any = None
    usage: dict = field(default_factory=dict)


@dataclass
class Message:
    role: str  # "user" | "assistant"
    content: str
    # Pictures sent with this message (a view of a Foundry scene, a stretch of the campaign map):
    # [{"media_type": "image/jpeg", "data": <base64>}]. Backends that cannot see say so in the text.
    images: list[dict] = field(default_factory=list)


def without_images(messages: list[Message]) -> list[Message]:
    """For a backend that cannot see: each picture becomes a line saying it was left out."""
    out = []
    for m in messages:
        note = f"\n\n[{len(m.images)} picture(s) attached, which this model cannot see.]" if m.images else ""
        out.append(Message(role=m.role, content=m.content + note))
    return out


class Provider:
    """One configured backend. Subclasses implement ``complete`` and ``stream``."""

    kind = "base"

    def __init__(self, name: str, settings: dict, data_dir):
        self.name = name
        self.settings = settings
        self.data_dir = data_dir

    @property
    def max_input_tokens(self) -> int:
        return int(self.settings.get("context", 200_000))

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 max_tokens: int = 32000) -> LLMResult:
        raise NotImplementedError

    def stream(self, system: str, messages: list[Message], *, max_tokens: int = 8000,
               on_usage: Callable[[dict], None] | None = None) -> Iterator[str]:
        """Yield the answer as it arrives. ``on_usage`` gets the backend's token report at the end, if it sends one."""
        raise NotImplementedError

    def describe(self) -> str:
        return f"{self.name} ({self.kind})"

    def close(self) -> None:
        pass


def estimate_tokens(text: str) -> int:
    # Conservative for English prose and for Greek or other non-Latin scripts.
    return int(len(text) / 3.2) + 1


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_loose(text: str) -> Any:
    """Parse JSON from a model reply that may wrap it in prose or code fences."""
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    m = _FENCE.search(text)
    if m:
        try:
            return json.loads(m.group(1))
        except ValueError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise LLMError("The model did not return valid JSON.")


def inline_refs(schema: dict) -> dict:
    """Resolve ``$ref``/``$defs`` so every backend's schema validator accepts it."""
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {}) or schema.pop("definitions", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                key = node["$ref"].split("/")[-1]
                return resolve(copy.deepcopy(defs[key]))
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def strict_schema(schema: dict) -> dict:
    """Inline refs, require every property, forbid extras, drop pydantic titles."""
    schema = inline_refs(schema)

    def walk(node):
        """``node`` is always a schema object here, never a properties map."""
        if not isinstance(node, dict):
            return
        node.pop("title", None)
        node.pop("default", None)
        props = node.get("properties")
        if isinstance(props, dict):
            node["required"] = list(props.keys())
            node["additionalProperties"] = False
            for sub in props.values():
                walk(sub)
        if isinstance(node.get("items"), dict):
            walk(node["items"])
        for key in ("anyOf", "oneOf", "allOf"):
            for sub in node.get(key) or []:
                walk(sub)

    walk(schema)
    return schema


def render_conversation(messages: list[Message]) -> str:
    """Flatten a chat history for backends that only take one prompt."""
    if len(messages) == 1:
        return messages[0].content
    parts = ["<conversation_so_far>"]
    for m in messages[:-1]:
        who = "GM" if m.role == "user" else "Assistant"
        parts.append(f"{who}: {m.content}")
    parts.append("</conversation_so_far>\n")
    parts.append(messages[-1].content)
    return "\n\n".join(parts)
