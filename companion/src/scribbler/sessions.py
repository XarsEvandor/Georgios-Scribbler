"""Session storage on disk.

Layout::

    sessions/<session_id>/
        session.json
        context.json            campaign context the module sends at processing time
        audio/<track>/<segment>/meta.json
        audio/<track>/<segment>/000001.part ...   raw MediaRecorder chunks
        transcript.json / transcript.md
        notes.json / journal.json

Chunks are stored one file each and concatenated at processing time, so an
out-of-order HTTP request never corrupts a recording.
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import fsutil

Status = Literal[
    "recording", "stopped", "transcribing", "transcribed", "generating", "ready", "published", "error"
]

SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def now_ms() -> int:
    return int(time.time() * 1000)


class Participant(BaseModel):
    track_id: str
    user_id: str = ""
    user_name: str = ""
    character_name: str = ""
    is_gm: bool = False
    source: Literal["browser", "loopback"] = "browser"


class Progress(BaseModel):
    step: str = ""
    pct: float = 0.0
    message: str = ""


class Session(BaseModel):
    id: str
    world_id: str
    world_title: str = ""
    number: int = 1
    title: str = ""
    date: str = ""
    status: Status = "recording"
    created_at: int = Field(default_factory=now_ms)
    started_at: int = Field(default_factory=now_ms)
    ended_at: int | None = None
    participants: dict[str, Participant] = Field(default_factory=dict)
    progress: Progress = Field(default_factory=Progress)
    error: str | None = None
    journal_uuid: str | None = None
    audio_purged: bool = False
    live: bool = True
    glossary: list[str] = Field(default_factory=list)


class SegmentMeta(BaseModel):
    track_id: str
    segment_id: str
    start_ms: int
    mime: str = "audio/webm"
    chunks: list[int] = Field(default_factory=list)
    bytes: int = 0
    last_chunk_at: int = Field(default_factory=now_ms)


def check_id(value: str, what: str) -> str:
    if not SAFE_ID.match(value or ""):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


class SessionStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._global = threading.Lock()

    def _lock(self, session_id: str) -> threading.Lock:
        with self._global:
            return self._locks.setdefault(session_id, threading.Lock())

    def dir(self, session_id: str) -> Path:
        return self.root / check_id(session_id, "session id")

    # ---- sessions -------------------------------------------------------

    def create(self, world_id: str, world_title: str = "", title: str = "", number: int | None = None,
               participants: list[Participant] | None = None) -> Session:
        check_id(world_id, "world id")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        session_id = f"{stamp}-{secrets.token_hex(2)}"
        if number is None:
            existing = [s.number for s in self.list(world_id)]
            number = max(existing, default=0) + 1
        session = Session(
            id=session_id, world_id=world_id, world_title=world_title, number=number, title=title,
            date=datetime.now().strftime("%Y-%m-%d"),
            participants={p.track_id: p for p in (participants or [])},
        )
        self.dir(session_id).mkdir(parents=True)
        self.save(session)
        return session

    def save(self, session: Session) -> None:
        path = self.dir(session.id) / "session.json"
        fsutil.write_atomic(path, session.model_dump_json(indent=2))

    def get(self, session_id: str) -> Session:
        path = self.dir(session_id) / "session.json"
        if not path.exists():
            raise KeyError(session_id)
        return Session.model_validate_json(fsutil.read_text(path))

    def update(self, session_id: str, **changes) -> Session:
        with self._lock(session_id):
            session = self.get(session_id)
            for key, value in changes.items():
                setattr(session, key, value)
            self.save(session)
            return session

    def set_progress(self, session_id: str, step: str, pct: float, message: str = "") -> None:
        self.update(session_id, progress=Progress(step=step, pct=round(pct, 3), message=message))

    def upsert_participant(self, session_id: str, participant: Participant) -> Session:
        with self._lock(session_id):
            session = self.get(session_id)
            session.participants[participant.track_id] = participant
            self.save(session)
            return session

    def list(self, world_id: str | None = None) -> list[Session]:
        out = []
        for path in self.root.glob("*/session.json"):
            try:
                s = Session.model_validate_json(fsutil.read_text(path))
            except Exception:
                continue
            if world_id is None or s.world_id == world_id:
                out.append(s)
        return sorted(out, key=lambda s: s.created_at)

    def delete(self, session_id: str) -> None:
        shutil.rmtree(self.dir(session_id), ignore_errors=True)

    # ---- context / artifacts -------------------------------------------

    def write_json(self, session_id: str, name: str, data) -> Path:
        path = self.dir(session_id) / name
        fsutil.write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False))
        return path

    def read_json(self, session_id: str, name: str, default=None):
        path = self.dir(session_id) / name
        if not path.exists():
            return default
        return json.loads(fsutil.read_text(path))

    def write_text(self, session_id: str, name: str, text: str) -> Path:
        path = self.dir(session_id) / name
        path.write_text(text, encoding="utf-8")
        return path

    # ---- audio ----------------------------------------------------------

    def audio_dir(self, session_id: str) -> Path:
        return self.dir(session_id) / "audio"

    def add_chunk(self, session_id: str, track_id: str, segment_id: str, seq: int, data: bytes,
                  start_ms: int, mime: str = "audio/webm") -> SegmentMeta:
        check_id(track_id, "track id")
        check_id(segment_id, "segment id")
        if seq < 0 or seq > 10_000_000:
            raise ValueError("seq out of range")
        seg_dir = self.audio_dir(session_id) / track_id / segment_id
        seg_dir.mkdir(parents=True, exist_ok=True)
        (seg_dir / f"{seq:07d}.part").write_bytes(data)
        with self._lock(f"{session_id}/{track_id}/{segment_id}"):
            meta_path = seg_dir / "meta.json"
            if meta_path.exists():
                meta = SegmentMeta.model_validate_json(fsutil.read_text(meta_path))
            else:
                meta = SegmentMeta(track_id=track_id, segment_id=segment_id, start_ms=start_ms, mime=mime)
            if seq not in meta.chunks:
                meta.chunks.append(seq)
                meta.bytes += len(data)
            meta.last_chunk_at = now_ms()
            fsutil.write_atomic(meta_path, meta.model_dump_json())
        return meta

    def segments(self, session_id: str) -> list[SegmentMeta]:
        out = []
        for meta_path in self.audio_dir(session_id).glob("*/*/meta.json"):
            out.append(SegmentMeta.model_validate_json(fsutil.read_text(meta_path)))
        return sorted(out, key=lambda m: (m.track_id, m.start_ms))

    def assemble_segment(self, session_id: str, meta: SegmentMeta) -> Path:
        """Concatenate chunk files in sequence order. Returns the assembled file.

        Chunks after a gap are dropped: a MediaRecorder stream that is missing a
        cluster in the middle cannot be decoded past the hole anyway.
        """
        seg_dir = self.audio_dir(session_id) / meta.track_id / meta.segment_id
        pcm = meta.mime.startswith("audio/L16")
        ext = ".wav" if pcm else ".ogg" if "ogg" in meta.mime else ".mp4" if "mp4" in meta.mime else ".webm"
        out = seg_dir / f"assembled{ext}"
        seqs = sorted(meta.chunks)
        data = bytearray()
        expected = seqs[0] if seqs else 0
        for seq in seqs:
            if seq != expected:
                break
            data += (seg_dir / f"{seq:07d}.part").read_bytes()
            expected += 1
        if pcm:  # raw 16 kHz mono from the loopback capture: wrap it in a WAV header
            import wave
            with wave.open(str(out), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(bytes(data[: len(data) // 2 * 2]))
        else:
            out.write_bytes(bytes(data))
        return out

    def purge_audio(self, session_id: str) -> None:
        shutil.rmtree(self.audio_dir(session_id), ignore_errors=True)
        shutil.rmtree(self.dir(session_id) / "progress", ignore_errors=True)
        self.update(session_id, audio_purged=True)

    def track_stats(self, session_id: str) -> dict[str, dict]:
        stats: dict[str, dict] = {}
        for meta in self.segments(session_id):
            s = stats.setdefault(meta.track_id, {"segments": 0, "bytes": 0, "last_chunk_at": 0})
            s["segments"] += 1
            s["bytes"] += meta.bytes
            s["last_chunk_at"] = max(s["last_chunk_at"], meta.last_chunk_at)
        return stats
