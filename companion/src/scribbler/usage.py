"""Token use of every LLM call, so the GM can see what notes and questions cost their plan.

One JSON line per call in usage.jsonl in the data folder. Calls that belong together, such as the
parts of one notes run or one assistant answer, share a run id.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

FIELDS = ("input", "cache_write", "cache_read", "output")
DAY = 86400


def normalize(raw: dict | None) -> dict | None:
    """Token counts from any backend's usage report, in one shape. None when the backend reported nothing."""
    raw = raw or {}
    per_model = raw.get("model_usage")
    if per_model:
        # Claude Code: every model the run used, including the small helper calls it makes itself.
        out = dict.fromkeys(FIELDS, 0)
        for m in per_model.values():
            out["input"] += int(m.get("inputTokens") or 0)
            out["cache_write"] += int(m.get("cacheCreationInputTokens") or 0)
            out["cache_read"] += int(m.get("cacheReadInputTokens") or 0)
            out["output"] += int(m.get("outputTokens") or 0)
        models = sorted(per_model, key=lambda k: -(per_model[k].get("costUSD") or 0))
    elif "input_tokens" in raw or "output_tokens" in raw:
        # Anthropic API, and Claude Code when it has no per-model breakdown.
        out = {"input": int(raw.get("input_tokens") or 0),
               "cache_write": int(raw.get("cache_creation_input_tokens") or 0),
               "cache_read": int(raw.get("cache_read_input_tokens") or 0),
               "output": int(raw.get("output_tokens") or 0)}
        models = [raw["model"]] if raw.get("model") else []
    elif "prompt_tokens" in raw or "completion_tokens" in raw:
        # OpenAI-compatible servers count cached prompt tokens inside prompt_tokens.
        cached = int((raw.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        out = {"input": int(raw.get("prompt_tokens") or 0) - cached, "cache_write": 0, "cache_read": cached,
               "output": int(raw.get("completion_tokens") or 0)}
        models = [raw["model"]] if raw.get("model") else []
    else:
        return None
    cost = raw.get("total_cost_usd")
    return {**out, "models": models, "cost_usd": round(float(cost), 6) if cost is not None else None}


def totals(entries: list[dict]) -> dict:
    out = {"calls": len(entries), **{f: sum(e.get(f, 0) for e in entries) for f in FIELDS}}
    out["total"] = sum(out[f] for f in FIELDS)
    costs = [e["cost_usd"] for e in entries if e.get("cost_usd") is not None]
    out["cost_usd"] = round(sum(costs), 4) if costs else None
    return out


class UsageLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._entries = self._load()

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:  # a line cut short when the app was killed mid-write
                continue
        return entries

    def recorder(self, task: str, provider, session_id: str | None = None) -> Callable[[dict], None]:
        """A callback for one run. Recording problems are logged and never fail the LLM call."""
        run = uuid.uuid4().hex[:12]

        def record(raw: dict) -> None:
            try:
                self.record(task, provider, raw, run=run, session_id=session_id)
            except Exception:
                log.exception("could not record token use")

        return record

    def record(self, task: str, provider, raw: dict | None, *, run: str, session_id: str | None = None) -> dict | None:
        tokens = normalize(raw)
        if tokens is None:
            return None
        entry = {"ts": round(time.time(), 1), "run": run, "task": task, "session_id": session_id,
                 "provider": provider.name, "kind": provider.kind, **tokens}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._entries.append(entry)
        return entry

    def entries(self) -> list[dict]:
        with self._lock:
            return list(self._entries)

    def summary(self, now: float | None = None, runs: int = 15) -> dict:
        now = now or time.time()
        entries = self.entries()
        week = [e for e in entries if e["ts"] >= now - 7 * DAY]
        previous = [e for e in entries if now - 14 * DAY <= e["ts"] < now - 7 * DAY]
        by_task: dict[str, list[dict]] = {}
        for e in week:
            by_task.setdefault(e["task"], []).append(e)
        grouped: dict[str, list[dict]] = {}
        for e in entries:
            grouped.setdefault(e["run"], []).append(e)
        recent = sorted(grouped.values(), key=lambda g: g[-1]["ts"], reverse=True)[:runs]
        return {"last_7_days": totals(week), "previous_7_days": totals(previous),
                "by_task": {task: totals(group) for task, group in sorted(by_task.items())},
                "runs": [self._run_view(g) for g in recent]}

    @staticmethod
    def _run_view(group: list[dict]) -> dict:
        models = list(dict.fromkeys(m for e in group for m in e.get("models") or []))
        first = group[0]
        return {"run": first["run"], "task": first["task"], "session_id": first.get("session_id"),
                "provider": first["provider"], "kind": first["kind"], "started": first["ts"],
                "ended": group[-1]["ts"], "models": models, **totals(group)}

    def for_session(self, session_id: str) -> dict | None:
        """Totals per task for one session, or None if nothing was recorded for it."""
        by_task: dict[str, list[dict]] = {}
        for e in self.entries():
            if e.get("session_id") == session_id:
                by_task.setdefault(e["task"], []).append(e)
        if not by_task:
            return None
        return {"all": totals([e for group in by_task.values() for e in group]),
                **{task: totals(group) for task, group in by_task.items()}}
