"""Transcript to structured notes, in one pass or chunk by chunk."""
from __future__ import annotations

import logging
from typing import Callable

from pydantic import ValidationError

from ..llm import LLMError, Provider, estimate_tokens
from ..transcript import normalize
from ..languages import notes_language_rule
from .prompts import NOTES_SYSTEM, SYNTHESIS_SYSTEM, notes_prompt, synthesis_prompt
from .schema import SessionNotes, Synthesis, notes_schema, synthesis_schema

log = logging.getLogger(__name__)

OUTPUT_RESERVE = 12_000


def _call(provider: Provider, system: str, prompt: str, schema: dict, model_cls, retries: int = 1,
          on_usage: Callable[[dict], None] | None = None):
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            result = provider.complete(system, prompt, schema=schema)
            if on_usage:  # before validating: a reply that fails validation still used tokens
                on_usage(result.usage)
            return model_cls.model_validate(result.data)
        except (ValidationError, LLMError, TypeError) as exc:
            last = exc
            log.warning("notes call failed (attempt %d): %s", attempt + 1, exc)
            if isinstance(exc, LLMError) and "JSON" not in str(exc):
                break
    raise LLMError(f"Could not get valid notes from {provider.describe()}: {last}")


def split_transcript(lines: list[str], max_tokens: int, overlap_lines: int = 6) -> list[str]:
    chunks, current, size = [], [], 0
    for line in lines:
        t = estimate_tokens(line) + 1
        if current and size + t > max_tokens:
            chunks.append("\n".join(current))
            current = current[-overlap_lines:]
            size = sum(estimate_tokens(x) + 1 for x in current)
        current.append(line)
        size += t
    if current:
        chunks.append("\n".join(current))
    return chunks


def merge_entities(parts: list[SessionNotes]) -> list[dict]:
    merged: dict[tuple, dict] = {}
    for part in parts:
        for e in part.entities:
            key = ("id", e.existing_id) if e.existing_id else (e.type, normalize(e.name))
            cur = merged.get(key)
            if cur is None:
                merged[key] = e.model_dump()
                continue
            cur["aliases"] = list(dict.fromkeys(cur["aliases"] + e.aliases))
            cur["facts"] += [f for f in e.facts if f not in cur["facts"]]
            if len(e.summary) > len(cur["summary"]):
                cur["summary"] = e.summary
            if e.status:
                cur["status"] = e.status
            seen = {(r["target"], r["relation"]) for r in cur["relationships"]}
            cur["relationships"] += [r.model_dump() for r in e.relationships if (r.target, r.relation) not in seen]
            cur["gm_only"] = cur["gm_only"] and e.gm_only
    return list(merged.values())


def merge_parts(parts: list[SessionNotes], synthesis: Synthesis) -> SessionNotes:
    threads: dict[str, dict] = {}
    for p in parts:
        for t in p.threads:
            threads[normalize(t.thread)] = t.model_dump()  # later parts carry the latest status
    quotes = [q for p in parts for q in p.quotes]
    return SessionNotes.model_validate({
        **synthesis.model_dump(),
        "scenes": [s.model_dump() for p in parts for s in p.scenes],
        "quotes": [q.model_dump() for q in quotes[:12]],
        "loot": [x.model_dump() for p in parts for x in p.loot],
        "threads": list(threads.values()),
        "rulings": [r.model_dump() for p in parts for r in p.rulings],
        "entities": merge_entities(parts),
    })


def generate_notes(provider: Provider, context: dict, session: dict, transcript_text: str,
                   progress: Callable[[float, str], None] | None = None, language: str = "",
                   on_usage: Callable[[dict], None] | None = None) -> SessionNotes:
    rule = notes_language_rule(language)
    notes_system = f"{NOTES_SYSTEM}\n\n{rule}"
    synthesis_system = f"{SYNTHESIS_SYSTEM}\n\n{rule}"
    full_prompt = notes_prompt(context, session, transcript_text)
    budget = provider.max_input_tokens - OUTPUT_RESERVE - estimate_tokens(notes_system)
    if estimate_tokens(full_prompt) <= budget:
        if progress:
            progress(0.1, f"Writing notes with {provider.describe()}")
        return _call(provider, notes_system, full_prompt, notes_schema(), SessionNotes, on_usage=on_usage)

    # Too long for this backend's context: notes per chunk, then one merge pass.
    overhead = estimate_tokens(notes_prompt(context, session, ""))
    chunk_budget = max(1500, budget - overhead)
    chunks = split_transcript(transcript_text.splitlines(), chunk_budget)
    log.info("transcript split into %d chunks for %s", len(chunks), provider.describe())
    parts: list[SessionNotes] = []
    for i, chunk in enumerate(chunks, 1):
        if progress:
            progress(0.1 + 0.75 * (i - 1) / len(chunks), f"Writing notes, part {i} of {len(chunks)}")
        parts.append(_call(provider, notes_system, notes_prompt(context, session, chunk, (i, len(chunks))),
                           notes_schema(), SessionNotes, on_usage=on_usage))
    if progress:
        progress(0.9, "Merging parts")
    synthesis = _call(provider, synthesis_system, synthesis_prompt(context, session, [p.model_dump() for p in parts]),
                      synthesis_schema(), Synthesis, on_usage=on_usage)
    return merge_parts(parts, synthesis)
