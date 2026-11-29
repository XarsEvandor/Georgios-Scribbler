"""Search index, assistant, live transcript and app-audio capture endpoints."""
from __future__ import annotations

import json
import logging
import threading

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import assistant as asst
from .capture import LoopbackCapture, list_audio_apps
from .corrections import Corrections, Rules
from .progressive import Progressive
from .rag import Embedder, Indexer, RagStore
from .usage import normalize as normalize_usage

log = logging.getLogger(__name__)

SYNCED_KINDS = ("journal", "session_notes", "entity")


class SyncRequest(BaseModel):
    world_id: str
    ids: list[dict] = Field(default_factory=list)


class UpsertRequest(BaseModel):
    documents: list[dict]


class DeleteRequest(BaseModel):
    ids: list[str]


class WorldRequest(BaseModel):
    world_id: str


class SearchRequest(BaseModel):
    world_id: str
    query: str
    k: int = 8
    kinds: list[str] | None = None


class LoopbackRequest(BaseModel):
    enabled: bool


class CorrectionRequest(BaseModel):
    world_id: str
    names: list[dict] = Field(default_factory=list)
    details: list[dict] = Field(default_factory=list)
    # Apply only: the sessions the GM left ticked in the preview (None: all of them).
    sessions: list[str] | None = None


class ChatRequest(BaseModel):
    world_id: str
    world_title: str = ""
    system: str = ""
    system_prompt: str = ""
    messages: list[dict]
    use_rag: bool = True
    use_live: bool = False
    session_id: str | None = None
    inventory: str = ""
    # Pictures with the GM's last message (a view of the scene, a stretch of the campaign map).
    images: list[dict] = Field(default_factory=list)
    # Georgios' Map Maker is there to measure routes: the assistant may ask it for one.
    map: bool = False
    # The town of the scene the GM has open (what "here" means), from Map Maker.
    map_here: str = ""
    # The way drawn on Map Maker's world map now ("Narkoc → Borgzah → Zugkatil, 76 mi").
    map_drawn: str = ""
    # The module can read and change sheets and journals, and sends what is open in Foundry.
    sheets: bool = False
    foundry_view: str = ""


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def attach(app: FastAPI, svc, auth) -> None:
    config = svc.config
    embedder = Embedder(config.get("rag", "embedding_model"), config.models_dir / "embeddings")
    rag = RagStore(config.data_dir / "rag.db", embedder, int(config.get("rag", "chunk_chars", default=900)),
                   int(config.get("rag", "chunk_overlap", default=150)))
    indexer = Indexer(rag, svc.store, config)
    live = Progressive(svc.store, svc.transcriber, config)
    capture = LoopbackCapture(svc.store)
    capture.on_chunk = live.on_chunk
    svc.extra.update(rag=indexer, live=live, capture=capture, rag_store=rag)
    deps = [Depends(auth)]

    # ---- search index ---------------------------------------------------

    @app.post("/api/rag/sync", dependencies=deps)
    def rag_sync(body: SyncRequest):
        known = rag.hashes(body.world_id, SYNCED_KINDS)
        incoming = {d["id"]: d.get("hash", "") for d in body.ids}
        need = [i for i, h in incoming.items() if known.get(i) != h]
        removed = [i for i in known if i not in incoming]
        if removed:
            rag.delete(removed)
        return {"need": need, "removed": len(removed)}

    @app.post("/api/rag/documents", dependencies=deps)
    def rag_upsert(body: UpsertRequest):
        chunks = 0
        for doc in body.documents:
            if not doc.get("id") or not doc.get("world_id"):
                raise HTTPException(400, "Each document needs an id and a world_id.")
            chunks += rag.upsert(doc)
        return {"ok": True, "documents": len(body.documents), "chunks": chunks}

    @app.post("/api/rag/delete", dependencies=deps)
    def rag_delete(body: DeleteRequest):
        rag.delete(body.ids)
        return {"ok": True}

    @app.get("/api/rag/stats", dependencies=deps)
    def rag_stats(world_id: str):
        return {**rag.stats(world_id), "pdf": indexer.pdf_status}

    @app.post("/api/rag/pdfs", dependencies=deps)
    def rag_pdfs(_body: WorldRequest):
        if indexer.pdf_status.get("running"):
            return {"ok": True, "files": indexer.pdf_status["total"], "running": True}
        files = indexer.pdf_files()
        threading.Thread(target=indexer.index_pdfs, name="gs-pdfs", daemon=True).start()
        return {"ok": True, "files": len(files)}

    @app.post("/api/rag/search", dependencies=deps)
    def rag_search(body: SearchRequest):
        hits = rag.search(body.world_id, body.query, body.k, body.kinds)
        return [{"title": h.title, "kind": h.kind, "uuid": h.uuid, "text": h.text, "score": round(h.score, 4),
                 "meta": h.meta} for h in hits]

    @app.post("/api/sessions/{session_id}/reindex", dependencies=deps)
    def reindex_session(session_id: str):
        return {"chunks": indexer.index_session(session_id)}

    # ---- corrections (a misheard name or a wrong detail, everywhere) -----

    corrections = Corrections(svc.store, config.data_dir / "corrections", reindex=indexer.index_session)
    svc.extra["corrections"] = corrections

    @app.post("/api/corrections/preview", dependencies=deps)
    def correction_preview(body: CorrectionRequest):
        return {"sessions": corrections.preview(body.world_id, Rules.parse(body.names, body.details))}

    @app.post("/api/corrections/apply", dependencies=deps)
    def correction_apply(body: CorrectionRequest):
        return corrections.apply(body.world_id, Rules.parse(body.names, body.details), body.sessions)

    @app.post("/api/corrections/{correction_id}/undo", dependencies=deps)
    def correction_undo(correction_id: str):
        return corrections.undo(correction_id)

    @app.put("/api/corrections/{correction_id}/foundry", dependencies=deps)
    def correction_save_foundry(correction_id: str, body: dict):
        corrections.save_foundry(correction_id, body)
        return {"ok": True}

    @app.get("/api/corrections/{correction_id}/foundry", dependencies=deps)
    def correction_load_foundry(correction_id: str):
        return corrections.load_foundry(correction_id)

    # ---- assistant ------------------------------------------------------

    @app.post("/api/assistant/chat", dependencies=deps)
    def chat(body: ChatRequest):
        if not body.messages or body.messages[-1].get("role") != "user":
            raise HTTPException(400, "The last message must come from the GM.")
        provider = svc.registry.for_task("assistant")
        hits = []
        if body.use_rag:
            query = asst.retrieval_query(body.messages)
            k = int(config.get("assistant", "max_retrieved_chunks", default=12))
            try:
                hits = rag.search(body.world_id, query, k)
            except Exception:
                log.exception("retrieval failed; answering without campaign context")
        # A question about a session: that session's own notes go in first, and its raw transcript snippets
        # make way for them (the notes say the same, better).
        focus = asst.session_focus(body.messages, svc.store.list(body.world_id), body.session_id)
        notes_block = ""
        if focus is not None:
            notes = svc.store.read_json(focus.id, "notes.json", default=None)
            if isinstance(notes, dict) and notes:
                notes_block = asst.session_notes_block(focus, notes)
                hits = [h for h in hits if not (h.kind == "transcript" and (h.session_id == focus.id or focus.title and focus.title in h.title))]
        sources = asst.sources_payload(hits, {})
        lines = []
        if body.use_live and body.session_id:
            minutes = float(config.get("assistant", "live_context_minutes", default=20))
            lines = live.recent(body.session_id, minutes)
        system = asst.build_system(body.system_prompt, body.world_title, body.system, map_available=body.map,
                                   map_here=body.map_here, map_drawn=body.map_drawn, sheets=body.sheets)
        context = "\n\n".join(x for x in (notes_block, asst.context_block(hits, {})) if x)
        messages = asst.build_messages(body.messages, context, asst.live_block(lines),
                                       body.inventory, images=asst.clean_images(body.images),
                                       view=body.foundry_view if body.sheets else "")

        record = svc.usage.recorder("assistant", provider, body.session_id)
        used: list[dict] = []

        def on_usage(raw: dict) -> None:
            used.append(raw)
            record(raw)

        def stream():
            yield sse("sources", sources)
            parts: list[str] = []
            try:
                for piece in provider.stream(system, messages, on_usage=on_usage):
                    parts.append(piece)
                    yield sse("text", {"text": piece})
                tokens = normalize_usage(used[-1]) if used else None
                yield sse("done", {**asst.postprocess("".join(parts), sources), "usage": tokens})
            except Exception as exc:
                log.exception("assistant failed")
                yield sse("error", {"message": str(exc)})

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---- live transcript and app capture --------------------------------

    @app.get("/api/sessions/{session_id}/live", dependencies=deps)
    def live_lines(session_id: str, since: int = 0):
        svc.store.get(session_id)
        return live.since(session_id, since)

    @app.get("/api/capture/apps", dependencies=deps)
    def capture_apps():
        return {"apps": list_audio_apps(), "configured": config.get("capture", "loopback_process")}

    @app.post("/api/sessions/{session_id}/loopback", dependencies=deps)
    def loopback(session_id: str, body: LoopbackRequest):
        session = svc.store.get(session_id)
        if body.enabled:
            if session.status != "recording":
                raise HTTPException(409, "This session is not recording.")
            app_name = config.get("capture", "loopback_process") or "Discord.exe"
            try:
                mode = capture.start(session_id, app_name)
            except RuntimeError as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"enabled": True, "message": f"Recording {mode} as an extra track."}
        if capture.session_id == session_id:
            capture.stop()
        return {"enabled": False}
