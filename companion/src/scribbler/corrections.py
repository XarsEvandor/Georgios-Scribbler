"""Corrections: a misheard name or a wrong detail, fixed in everything the companion keeps for a world.

A correction is a set of rules. A name rule replaces a spelling where it stands as a whole word, in its
own case or in capitals ("Alys" -> "Alice", "ALYS" -> "ALICE", never inside "Alyssum"). A detail rule
replaces an exact phrase ("Drogo, a fisherman" -> "Drogo, the cook"). The GM sees every change before
anything is written (preview), and can undo the whole correction: the files it changed are kept as they
were under <data>/corrections/<id>/. The Foundry module keeps its own undo data there too.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import fsutil
from .sessions import SessionStore

MAX_RULES = 20
NAME_LEN = 80
PHRASE_LEN = 400

# A session's files that hold text the table said or the notes wrote (audio has none).
SESSION_FILES = ("session.json", "transcript.json", "transcript.md", "notes.json", "journal.json", "context.json")
# Keys whose values are ids, paths or hashes: never touched.
SKIP_KEYS = {"id", "uuid", "session_id", "world_id", "track_id", "segment_id", "user_id", "actor_id", "path", "file",
             "files", "sha", "hash", "journal_uuid", "created", "updated", "status"}


@dataclass
class Rules:
    names: list[tuple[str, str]] = field(default_factory=list)
    details: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def parse(cls, names: list | None, details: list | None) -> "Rules":
        def pairs(items, a: str, b: str, limit: int) -> list[tuple[str, str]]:
            out = []
            for x in (items or [])[:MAX_RULES]:
                if not isinstance(x, dict):
                    continue
                src, dst = str(x.get(a) or "").strip(), str(x.get(b) or "").strip()
                if src and src != dst and len(src) <= limit and len(dst) <= limit:
                    out.append((src, dst))
            return out
        rules = cls(pairs(names, "from", "to", NAME_LEN), pairs(details, "before", "after", PHRASE_LEN))
        if not rules.names and not rules.details:
            raise ValueError("a correction needs at least one name (from, to) or detail (before, after)")
        return rules

    def to_dict(self) -> dict:
        return {"names": [{"from": a, "to": b} for a, b in self.names],
                "details": [{"before": a, "after": b} for a, b in self.details]}

    def _name_re(self, src: str) -> re.Pattern:
        forms = sorted({re.escape(src), re.escape(src.upper())}, key=len, reverse=True)
        return re.compile(rf"(?<!\w)(?:{'|'.join(forms)})(?!\w)")

    def apply(self, text: str) -> tuple[str, int]:
        """The text with every rule applied, and how many replacements were made."""
        count = 0
        for src, dst in self.names:
            def sub(m: re.Match, src=src, dst=dst) -> str:
                return dst.upper() if m.group(0) == src.upper() and src != src.upper() else dst
            text, n = self._name_re(src).subn(sub, text)
            count += n
        for before, after in self.details:
            n = text.count(before)
            if n:
                text = text.replace(before, after)
                count += n
        return text, count


def fix_json(value, rules: Rules, key: str | None = None, samples: list | None = None) -> tuple[object, int]:
    """A JSON value with the rules applied to every string, except ids, paths and hashes."""
    if isinstance(value, str):
        if key in SKIP_KEYS or (key or "").endswith("_id"):
            return value, 0
        new, n = rules.apply(value)
        if n and samples is not None and len(samples) < 3:
            samples.append(snippet(value, new))
        return new, n
    if isinstance(value, list):
        out, total = [], 0
        for x in value:
            y, n = fix_json(x, rules, key, samples)
            out.append(y)
            total += n
        return out, total
    if isinstance(value, dict):
        out, total = {}, 0
        for k, x in value.items():
            y, n = fix_json(x, rules, k, samples)
            out[k] = y
            total += n
        return out, total
    return value, 0


def snippet(before: str, after: str, width: int = 70) -> dict:
    """Where two texts first differ, with some words around it."""
    i = 0
    while i < min(len(before), len(after)) and before[i] == after[i]:
        i += 1
    j = 0
    while j < min(len(before), len(after)) - i and before[-1 - j] == after[-1 - j]:
        j += 1
    start = max(0, i - width)
    cut = lambda s, end: ("…" if start else "") + s[start:end] + ("…" if end < len(s) else "")
    return {"before": cut(before, min(len(before), len(before) - j + width)),
            "after": cut(after, min(len(after), len(after) - j + width))}


def fix_file(path: Path, rules: Rules) -> tuple[str | None, int, list[dict]]:
    """The file's new text (None when nothing changes), how many replacements, and a few samples."""
    if not path.exists():
        return None, 0, []
    text = fsutil.read_text(path)
    samples: list[dict] = []
    if path.suffix == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return None, 0, []
        new, n = fix_json(data, rules, samples=samples)
        return (json.dumps(new, indent=2, ensure_ascii=False) if n else None), n, samples
    new, n = rules.apply(text)
    if n:
        for a, b in zip(text.splitlines(), new.splitlines()):
            if a != b and len(samples) < 3:
                samples.append(snippet(a, b))
    return (new if n else None), n, samples


class Corrections:
    """Preview, apply and undo corrections over a world's sessions."""

    def __init__(self, store: SessionStore, root: Path, reindex=None):
        self.store = store
        self.root = root
        self.reindex = reindex or (lambda session_id: None)

    def _sessions(self, world_id: str, only: list[str] | None = None):
        for s in self.store.list(world_id):
            if only is None or s.id in only:
                yield s

    def preview(self, world_id: str, rules: Rules) -> list[dict]:
        out = []
        for s in self._sessions(world_id):
            files = []
            for name in SESSION_FILES:
                new, n, samples = fix_file(self.store.dir(s.id) / name, rules)
                if new is not None:
                    files.append({"file": name, "count": n, "samples": samples})
            if files:
                out.append({"session_id": s.id, "title": s.title or s.id, "number": s.number, "count": sum(f["count"] for f in files),
                            "files": files})
        return out

    def apply(self, world_id: str, rules: Rules, sessions: list[str] | None = None) -> dict:
        cid = uuid.uuid4().hex[:16]
        base = self.root / cid
        changed: dict[str, list[str]] = {}
        for s in self._sessions(world_id, sessions):
            for name in SESSION_FILES:
                path = self.store.dir(s.id) / name
                new, n, _ = fix_file(path, rules)
                if new is None:
                    continue
                keep = base / s.id / name
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, keep)
                fsutil.write_atomic(path, new)
                changed.setdefault(s.id, []).append(name)
        manifest = {"id": cid, "world_id": world_id, "created": int(time.time() * 1000), **rules.to_dict(), "sessions": changed}
        base.mkdir(parents=True, exist_ok=True)
        fsutil.write_atomic(base / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        for sid in changed:
            self.reindex(sid)
        return manifest

    def manifest(self, cid: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{16}", cid):
            raise ValueError("bad correction id")
        path = self.root / cid / "manifest.json"
        if not path.exists():
            raise KeyError(f"no correction {cid}")
        return json.loads(fsutil.read_text(path))

    def undo(self, cid: str) -> dict:
        m = self.manifest(cid)
        if m.get("undone"):
            return m
        for sid, names in m["sessions"].items():
            for name in names:
                keep = self.root / cid / sid / name
                if keep.exists():
                    shutil.copy2(keep, self.store.dir(sid) / name)
            self.reindex(sid)
        m["undone"] = int(time.time() * 1000)
        fsutil.write_atomic(self.root / cid / "manifest.json", json.dumps(m, indent=2, ensure_ascii=False))
        return m

    def save_foundry(self, cid: str, data: dict) -> None:
        self.manifest(cid)
        fsutil.write_atomic(self.root / cid / "foundry.json", json.dumps(data, ensure_ascii=False))

    def load_foundry(self, cid: str) -> dict:
        self.manifest(cid)
        path = self.root / cid / "foundry.json"
        return json.loads(fsutil.read_text(path)) if path.exists() else {}
