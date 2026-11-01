"""Feeding the index: session transcripts and PDF folders."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from ..sessions import SessionStore
from ..transcript import format_ts, speaker_label
from .store import GLOBAL_WORLD, RagStore

log = logging.getLogger(__name__)


class Indexer:
    def __init__(self, store: RagStore, sessions: SessionStore, config):
        self.store = store
        self.sessions = sessions
        self.config = config
        self.pdf_status: dict = {"running": False, "done": 0, "total": 0, "errors": []}

    def index_session(self, session_id: str) -> int:
        """Index a session's transcript as windows of consecutive turns."""
        transcript = self.sessions.read_json(session_id, "transcript.json")
        if not transcript:
            return 0
        session = self.sessions.get(session_id)
        participants = transcript.get("participants") or {}
        size = int(self.config.get("rag", "chunk_chars", default=900))
        chunks, lines, length, start = [], [], 0, None
        for t in transcript.get("turns") or []:
            line = f"[{format_ts(t['start'])}] {speaker_label(participants.get(t['track_id']), t['track_id'])}: {t['text']}"
            if lines and length + len(line) > size:
                chunks.append({"text": "\n".join(lines), "meta": {"start": start}})
                lines, length = lines[-1:], len(lines[-1])
                start = None
            if start is None:
                start = t["start"]
            lines.append(line)
            length += len(line) + 1
        if lines:
            chunks.append({"text": "\n".join(lines), "meta": {"start": start}})
        doc = {
            "id": f"transcript:{session_id}", "world_id": session.world_id, "kind": "transcript",
            "title": f"Session {session.number} transcript" + (f" ({session.title})" if session.title else ""),
            "session_id": session_id, "hash": str(len(chunks)),
        }
        return self.store.upsert(doc, chunks)

    def pdf_files(self) -> list[Path]:
        files: list[Path] = []
        for folder in self.config.get("rag", "pdf_folders", default=[]) or []:
            p = Path(folder)
            if p.is_file() and p.suffix.lower() == ".pdf":
                files.append(p)
            elif p.is_dir():
                files += sorted(p.rglob("*.pdf"))
        return files

    def index_pdfs(self) -> dict:
        from pypdf import PdfReader

        files = self.pdf_files()
        self.pdf_status = {"running": True, "done": 0, "total": len(files), "errors": []}
        known = self.store.hashes(GLOBAL_WORLD, ("pdf",))
        seen: set[str] = set()
        size = int(self.config.get("rag", "chunk_chars", default=900))
        overlap = int(self.config.get("rag", "chunk_overlap", default=150))
        from .store import chunk_text

        for path in files:
            doc_id = "pdf:" + hashlib.sha1(str(path.resolve()).lower().encode()).hexdigest()[:16]
            seen.add(doc_id)
            stat = path.stat()
            file_hash = f"{stat.st_size}-{int(stat.st_mtime)}"
            if known.get(doc_id) == file_hash:
                self.pdf_status["done"] += 1
                continue
            try:
                reader = PdfReader(str(path))
                chunks = []
                for page_no, page in enumerate(reader.pages, 1):
                    text = page.extract_text() or ""
                    for piece in chunk_text(text, size, overlap):
                        chunks.append({"text": piece, "meta": {"page": page_no}})
                self.store.upsert({"id": doc_id, "world_id": GLOBAL_WORLD, "kind": "pdf", "title": path.stem,
                                   "folder": str(path.parent), "hash": file_hash}, chunks)
                log.info("indexed %s (%d chunks)", path.name, len(chunks))
            except Exception as exc:
                log.warning("could not index %s: %s", path, exc)
                self.pdf_status["errors"].append(f"{path.name}: {exc}")
            self.pdf_status["done"] += 1
        stale = [d for d in known if d not in seen]
        if stale:
            self.store.delete(stale)
        self.pdf_status["running"] = False
        return self.pdf_status
