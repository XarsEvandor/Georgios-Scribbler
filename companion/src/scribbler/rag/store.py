"""Local hybrid search index: SQLite FTS5 (keywords) + embeddings (meaning), merged by rank fusion.

Keyword search carries the invented names a fantasy campaign is full of;
embeddings catch paraphrases ("the dwarf who runs the tavern").
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  id TEXT PRIMARY KEY, world_id TEXT, kind TEXT, title TEXT, uuid TEXT, entry_uuid TEXT,
  folder TEXT, session_id TEXT, hash TEXT, updated_at REAL
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT, world_id TEXT, ord INTEGER, text TEXT,
  meta TEXT, embedding BLOB
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS chunks_world ON chunks(world_id);
CREATE INDEX IF NOT EXISTS docs_world ON docs(world_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, title, tokenize='unicode61 remove_diacritics 2');
"""

GLOBAL_WORLD = "*"  # PDFs and other sources shared by every world


@dataclass
class Hit:
    chunk_id: int
    doc_id: str
    title: str
    kind: str
    uuid: str | None
    session_id: str | None
    text: str
    meta: dict
    score: float


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    """Split on paragraph and sentence boundaries into pieces of about ``size`` characters."""
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    sentences = re.split(r"(?<=[.!?;:])\s+|\n+", text)
    chunks, current = [], ""
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        while len(s) > size:  # one enormous "sentence" (tables, lists): hard split
            head, s = s[:size], s[size - overlap:]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(head)
        if len(current) + len(s) + 1 > size and current:
            chunks.append(current)
            tail = current[-overlap:]
            current = tail[tail.find(" ") + 1:] if " " in tail else tail
        current = f"{current} {s}".strip()
    if current:
        chunks.append(current)
    return chunks


def fts_query(text: str) -> str:
    """User text to a safe FTS5 OR-query of quoted terms."""
    terms = [t for t in re.findall(r"\w+", text.lower(), re.UNICODE) if len(t) > 1]
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "what", "who", "is", "was", "did", "do", "we",
            "how", "does", "with", "for", "it", "that", "this", "at", "be", "are", "you", "i", "me", "my"}
    terms = [t for t in terms if t not in stop][:24]
    return " OR ".join(f'"{t}"' for t in terms)


class Embedder:
    def __init__(self, model_name: str, cache_dir: Path):
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding
                log.info("loading embedding model %s", self.model_name)
                self._model = TextEmbedding(self.model_name, cache_dir=str(self.cache_dir))
            return self._model

    def _prefix(self, kind: str) -> str:
        return f"{kind}: " if "e5" in self.model_name.lower() else ""

    def passages(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        model = self._load()
        vecs = np.array(list(model.embed([self._prefix("passage") + t for t in texts], batch_size=32)), dtype=np.float32)
        return _normalize(vecs)

    def query(self, text: str) -> np.ndarray:
        model = self._load()
        vec = np.array(list(model.embed([self._prefix("query") + text])), dtype=np.float32)
        return _normalize(vec)[0]


def _normalize(v: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return v / norms


class RagStore:
    def __init__(self, path: Path, embedder: Embedder, chunk_chars: int = 900, overlap: int = 150):
        self.path = Path(path)
        self.embedder = embedder
        self.chunk_chars = chunk_chars
        self.overlap = overlap
        self._lock = threading.RLock()
        self._matrix: dict[str, tuple[np.ndarray, np.ndarray]] = {}  # world -> (ids, vectors)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.execute("PRAGMA journal_mode=WAL")

    # ---- writes ---------------------------------------------------------

    def hashes(self, world_id: str, kinds: tuple[str, ...] | None = None) -> dict[str, str]:
        sql = "SELECT id, hash FROM docs WHERE world_id = ?"
        args: list = [world_id]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        with self._lock:
            return {r["id"]: r["hash"] for r in self._db.execute(sql, args)}

    def upsert(self, doc: dict, chunks_meta: list[dict] | None = None) -> int:
        """Replace one document. ``chunks_meta`` lets callers supply pre-split chunks with metadata."""
        if chunks_meta is None:
            chunks_meta = [{"text": t, "meta": {}} for t in chunk_text(doc.get("text", ""), self.chunk_chars, self.overlap)]
        texts = [c["text"] for c in chunks_meta]
        title = doc.get("title") or ""
        vecs = self.embedder.passages([f"{title}\n{t}" for t in texts]) if texts else None
        with self._lock:
            self._delete_locked(doc["id"])
            self._db.execute(
                "INSERT INTO docs (id, world_id, kind, title, uuid, entry_uuid, folder, session_id, hash, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (doc["id"], doc.get("world_id") or GLOBAL_WORLD, doc.get("kind", "journal"), title, doc.get("uuid"),
                 doc.get("entry_uuid"), doc.get("folder"), doc.get("session_id"), doc.get("hash", ""), time.time()))
            for i, c in enumerate(chunks_meta):
                cur = self._db.execute(
                    "INSERT INTO chunks (doc_id, world_id, ord, text, meta, embedding) VALUES (?,?,?,?,?,?)",
                    (doc["id"], doc.get("world_id") or GLOBAL_WORLD, i, c["text"], json.dumps(c.get("meta") or {}),
                     vecs[i].tobytes()))
                self._db.execute("INSERT INTO chunks_fts (rowid, text, title) VALUES (?,?,?)",
                                 (cur.lastrowid, c["text"], title))
            self._db.commit()
            self._matrix.pop(doc.get("world_id") or GLOBAL_WORLD, None)
        return len(chunks_meta)

    def _delete_locked(self, doc_id: str) -> None:
        rows = self._db.execute("SELECT id, world_id FROM chunks WHERE doc_id = ?", (doc_id,)).fetchall()
        for r in rows:
            self._db.execute("DELETE FROM chunks_fts WHERE rowid = ?", (r["id"],))
            self._matrix.pop(r["world_id"], None)
        self._db.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
        self._db.execute("DELETE FROM docs WHERE id = ?", (doc_id,))

    def delete(self, doc_ids: list[str]) -> None:
        with self._lock:
            for d in doc_ids:
                self._delete_locked(d)
            self._db.commit()

    # ---- reads ----------------------------------------------------------

    def stats(self, world_id: str) -> dict:
        with self._lock:
            rows = self._db.execute(
                "SELECT kind, COUNT(*) AS n FROM docs WHERE world_id IN (?, ?) GROUP BY kind",
                (world_id, GLOBAL_WORLD)).fetchall()
            chunks = self._db.execute("SELECT COUNT(*) FROM chunks WHERE world_id IN (?, ?)",
                                      (world_id, GLOBAL_WORLD)).fetchone()[0]
        return {"documents": {r["kind"]: r["n"] for r in rows}, "chunks": chunks}

    def _vectors(self, world_id: str) -> tuple[np.ndarray, np.ndarray]:
        with self._lock:
            if world_id not in self._matrix:
                rows = self._db.execute("SELECT id, embedding FROM chunks WHERE world_id = ?", (world_id,)).fetchall()
                ids = np.array([r["id"] for r in rows], dtype=np.int64)
                vecs = (np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
                        if rows else np.zeros((0, 1), dtype=np.float32))
                self._matrix[world_id] = (ids, vecs)
            return self._matrix[world_id]

    def search(self, world_id: str, query: str, k: int = 8, kinds: list[str] | None = None) -> list[Hit]:
        worlds = [world_id, GLOBAL_WORLD]
        ranked: dict[int, float] = {}
        rrf_k = 60

        q = fts_query(query)
        if q:
            with self._lock:
                rows = self._db.execute(
                    "SELECT chunks_fts.rowid AS id FROM chunks_fts JOIN chunks ON chunks.id = chunks_fts.rowid "
                    "WHERE chunks_fts MATCH ? AND chunks.world_id IN (?, ?) ORDER BY bm25(chunks_fts) LIMIT 40",
                    (q, *worlds)).fetchall()
            for rank, r in enumerate(rows):
                ranked[r["id"]] = ranked.get(r["id"], 0) + 1 / (rrf_k + rank)

        qv = self.embedder.query(query)
        for w in worlds:
            ids, vecs = self._vectors(w)
            if not len(ids):
                continue
            sims = vecs @ qv
            top = np.argsort(-sims)[:40]
            for rank, idx in enumerate(top):
                cid = int(ids[idx])
                ranked[cid] = ranked.get(cid, 0) + 1 / (rrf_k + rank)

        if not ranked:
            return []
        order = sorted(ranked, key=ranked.get, reverse=True)
        hits: list[Hit] = []
        with self._lock:
            for cid in order:
                r = self._db.execute(
                    "SELECT chunks.id, chunks.doc_id, chunks.text, chunks.meta, docs.title, docs.kind, docs.uuid, "
                    "docs.session_id FROM chunks JOIN docs ON docs.id = chunks.doc_id WHERE chunks.id = ?",
                    (cid,)).fetchone()
                if r is None or (kinds and r["kind"] not in kinds):
                    continue
                hits.append(Hit(chunk_id=r["id"], doc_id=r["doc_id"], title=r["title"], kind=r["kind"], uuid=r["uuid"],
                                session_id=r["session_id"], text=r["text"], meta=json.loads(r["meta"] or "{}"),
                                score=ranked[cid]))
                if len(hits) >= k:
                    break
        return hits

    def close(self) -> None:
        with self._lock:
            self._db.close()
