"""HTTP API the Foundry module talks to. Binds to 127.0.0.1 only."""
from __future__ import annotations

import hmac
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .config import Config
from .jobs import Job, JobRunner
from .languages import notes_language
from .llm import LLMError, Registry
from .notes import generate_notes, render_journal
from .sessions import Participant, Progress, SessionStore, now_ms
from .transcribe import Transcriber, transcribe_session
from .usage import UsageLog

log = logging.getLogger(__name__)

MAX_CHUNK_BYTES = 8 * 1024 * 1024


class CreateSession(BaseModel):
    world_id: str
    world_title: str = ""
    title: str = ""
    number: int | None = None
    participants: list[Participant] = Field(default_factory=list)
    live: bool = True
    glossary: list[str] = Field(default_factory=list)


class PatchSession(BaseModel):
    title: str | None = None
    number: int | None = None


class ProcessRequest(BaseModel):
    steps: list[str] = Field(default_factory=lambda: ["transcribe", "notes"])
    context: dict = Field(default_factory=dict)


class ProposalUpdate(BaseModel):
    status: str
    entity_uuid: str | None = None


class Published(BaseModel):
    journal_uuid: str


class LLMTest(BaseModel):
    provider: str


class Services:
    def __init__(self, config: Config):
        self.config = config
        self.store = SessionStore(config.sessions_dir)
        self.registry = Registry(config)
        self.transcriber = Transcriber(config)
        self.jobs = JobRunner()
        self.usage = UsageLog(config.data_dir / "usage.jsonl")
        self.extra: dict[str, Any] = {}


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config()
    svc = Services(config)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        capture = svc.extra.get("capture")
        if capture:
            capture.stop()
        svc.jobs.stop()
        svc.registry.close()

    app = FastAPI(title="Georgios Scribbler companion", version=__version__, lifespan=lifespan)
    app.state.svc = svc

    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["*"], max_age=600)

    @app.middleware("http")
    async def private_network(request: Request, call_next):
        # Chrome asks before a public page may call localhost; this header is the answer.
        try:
            response = await call_next(request)
        except Exception as exc:
            # Answer with a readable error the browser is allowed to see. Without the CORS header the
            # module would only report "can't reach the companion".
            log.exception("request failed: %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": f"Companion error: {exc}"}, status_code=500,
                                    headers={"Access-Control-Allow-Origin": "*"})
        if request.headers.get("access-control-request-private-network"):
            response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response

    def auth(x_scribbler_token: str | None = Header(default=None)):
        if not x_scribbler_token or not hmac.compare_digest(x_scribbler_token, config.token):
            raise HTTPException(401, "Missing or wrong pairing token.")

    @app.exception_handler(LLMError)
    async def llm_error(_request, exc: LLMError):
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(KeyError)
    async def not_found(_request, exc: KeyError):
        return JSONResponse({"detail": f"Not found: {exc}"}, status_code=404)

    @app.exception_handler(ValueError)
    async def bad_value(_request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    # ---- health and config ---------------------------------------------

    @app.get("/api/health")
    def health(x_scribbler_token: str | None = Header(default=None)):
        paired = bool(x_scribbler_token) and hmac.compare_digest(x_scribbler_token or "", config.token)
        return {"ok": True, "name": "georgios-scribbler", "version": __version__, "paired": paired}

    @app.get("/api/status", dependencies=[Depends(auth)])
    def status():
        providers = {}
        for name in (config.get("providers") or {}):
            try:
                providers[name] = svc.registry.provider(name).describe()
            except LLMError as exc:
                providers[name] = f"error: {exc}"
        return {"version": __version__, "providers": providers, "tasks": config.get("tasks"),
                "whisper": config.get("whisper"), "jobs": svc.jobs.busy(),
                "features": sorted(svc.extra.keys())}

    @app.get("/api/usage", dependencies=[Depends(auth)])
    def usage():
        return svc.usage.summary()

    @app.get("/api/languages")
    def languages():
        from .languages import LANGUAGES, MIXED_STYLE
        return [{"code": c, "name": n, "native": native, "mixed_hint": c in MIXED_STYLE}
                for c, (n, native) in LANGUAGES.items()]

    @app.get("/api/config", dependencies=[Depends(auth)])
    def get_config():
        return config.public_view()

    @app.put("/api/config", dependencies=[Depends(auth)])
    def put_config(body: dict):
        return config.update(body)

    @app.post("/api/llm/test", dependencies=[Depends(auth)])
    def llm_test(body: LLMTest):
        provider = svc.registry.provider(body.provider)
        t = time.time()
        result = provider.complete("You are a test endpoint.", "Reply with exactly: Georgios Scribbler ready.",
                                   max_tokens=50)
        svc.usage.recorder("test", provider)(result.usage)
        return {"ok": True, "text": result.text.strip(), "seconds": round(time.time() - t, 1),
                "provider": provider.describe()}

    # ---- sessions -------------------------------------------------------

    def session_view(session_id: str) -> dict:
        s = svc.store.get(session_id)
        view = s.model_dump()
        view["tracks"] = svc.store.track_stats(session_id)
        view["queue_position"] = svc.jobs.position(session_id)
        view["has_transcript"] = (svc.store.dir(session_id) / "transcript.json").exists()
        view["has_journal"] = (svc.store.dir(session_id) / "journal.json").exists()
        live = svc.extra.get("live")
        view["transcription"] = live.stats(session_id) if live else None
        view["usage"] = svc.usage.for_session(session_id)
        return view

    @app.get("/api/sessions", dependencies=[Depends(auth)])
    def list_sessions(world_id: str | None = None):
        return [session_view(s.id) for s in svc.store.list(world_id)]

    @app.post("/api/sessions", dependencies=[Depends(auth)])
    def create_session(body: CreateSession):
        s = svc.store.create(body.world_id, body.world_title, body.title, body.number, body.participants)
        svc.store.update(s.id, live=body.live, glossary=body.glossary[:150])
        return session_view(s.id)

    @app.get("/api/sessions/{session_id}", dependencies=[Depends(auth)])
    def get_session(session_id: str):
        return session_view(session_id)

    @app.patch("/api/sessions/{session_id}", dependencies=[Depends(auth)])
    def patch_session(session_id: str, body: PatchSession):
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        svc.store.update(session_id, **changes)
        return session_view(session_id)

    @app.delete("/api/sessions/{session_id}", dependencies=[Depends(auth)])
    def delete_session(session_id: str):
        svc.store.delete(session_id)
        return {"ok": True}

    @app.post("/api/sessions/{session_id}/participants", dependencies=[Depends(auth)])
    def add_participant(session_id: str, body: Participant):
        svc.store.upsert_participant(session_id, body)
        return session_view(session_id)

    @app.post("/api/sessions/{session_id}/stop", dependencies=[Depends(auth)])
    def stop_session(session_id: str):
        s = svc.store.get(session_id)
        capture = svc.extra.get("capture")
        if capture and capture.session_id == session_id:
            capture.stop()
        if s.status == "recording":
            svc.store.update(session_id, status="stopped", ended_at=now_ms())
        return session_view(session_id)

    @app.post("/api/sessions/{session_id}/audio/{track_id}/{segment_id}", dependencies=[Depends(auth)])
    async def upload_chunk(session_id: str, track_id: str, segment_id: str, request: Request, seq: int,
                           start_ms: int, mime: str = "audio/webm"):
        data = await request.body()
        if not data:
            raise HTTPException(400, "Empty chunk.")
        if len(data) > MAX_CHUNK_BYTES:
            raise HTTPException(413, "Chunk too large.")
        s = svc.store.get(session_id)
        if s.status != "recording":
            raise HTTPException(409, "This session is not recording.")
        meta = svc.store.add_chunk(session_id, track_id, segment_id, seq, data, start_ms, mime)
        live = svc.extra.get("live")
        if live:
            live.on_chunk(session_id, meta)
        return {"ok": True, "bytes": meta.bytes, "chunks": len(meta.chunks)}

    # ---- processing -----------------------------------------------------

    def run_pipeline(session_id: str, steps: list[str], context: dict) -> None:
        store = svc.store

        def progress(step: str, lo: float, hi: float):
            return lambda pct, msg: store.set_progress(session_id, step, lo + (hi - lo) * pct, msg)

        try:
            if "transcribe" in steps:
                changes = {"status": "transcribing", "error": None}
                if context.get("glossary"):
                    changes["glossary"] = context["glossary"][:150]
                store.update(session_id, **changes)
                transcribe_session(store, session_id, svc.extra["live"], progress=progress("transcribe", 0.0, 1.0))
                store.update(session_id, status="transcribed")
            if "notes" in steps:
                transcript_path = store.dir(session_id) / "transcript.txt"
                if not transcript_path.exists():
                    raise RuntimeError("Transcribe the session before writing notes.")
                provider = svc.registry.for_task("notes")
                if provider.kind == "llama_server":
                    svc.transcriber.unload()  # give the local LLM the VRAM
                store.update(session_id, status="generating", error=None)
                session = store.get(session_id).model_dump()
                notes = generate_notes(provider, context, session, transcript_path.read_text(encoding="utf-8"),
                                       progress=progress("notes", 0.0, 1.0), language=notes_language(config),
                                       on_usage=svc.usage.recorder("notes", provider, session_id))
                store.write_json(session_id, "notes.json", notes.model_dump())
                transcript = store.read_json(session_id, "transcript.json", {})
                store.write_json(session_id, "journal.json", render_journal(session, notes, transcript))
                store.update(session_id, title=notes.title)  # the index names the transcript after it
            indexer = svc.extra.get("rag")
            if indexer:
                store.set_progress(session_id, "index", 0.95, "Indexing for the assistant")
                indexer.index_session(session_id)
            # "ready" comes last: Foundry publishes the moment it sees it, so nothing may still be running.
            done = Progress(step="done", pct=1.0, message="Done")
            if "notes" in steps:
                store.update(session_id, status="ready", progress=done)
            else:
                store.update(session_id, progress=done)
        except Exception as exc:
            log.exception("pipeline failed for %s", session_id)
            store.update(session_id, status="error", error=str(exc))

    @app.post("/api/sessions/{session_id}/process", dependencies=[Depends(auth)])
    def process(session_id: str, body: ProcessRequest):
        s = svc.store.get(session_id)
        if s.status == "recording":
            svc.store.update(session_id, status="stopped", ended_at=now_ms())
        svc.store.write_json(session_id, "context.json", body.context)
        steps = [x for x in body.steps if x in ("transcribe", "notes")]
        accepted = svc.jobs.submit(Job(key=session_id, label=f"session {s.number}",
                                       fn=lambda: run_pipeline(session_id, steps, body.context)))
        if not accepted:
            raise HTTPException(409, "This session is already queued or processing.")
        svc.store.set_progress(session_id, "queued", 0.0, "Waiting in queue")
        return session_view(session_id)

    @app.get("/api/sessions/{session_id}/transcript", dependencies=[Depends(auth)])
    def get_transcript(session_id: str):
        data = svc.store.read_json(session_id, "transcript.json")
        if data is None:
            raise HTTPException(404, "No transcript yet.")
        return data

    @app.get("/api/sessions/{session_id}/journal", dependencies=[Depends(auth)])
    def get_journal(session_id: str):
        data = svc.store.read_json(session_id, "journal.json")
        if data is None:
            raise HTTPException(404, "No journal yet.")
        return data

    @app.post("/api/sessions/{session_id}/proposals/{proposal_id}", dependencies=[Depends(auth)])
    def update_proposal(session_id: str, proposal_id: str, body: ProposalUpdate):
        if body.status not in ("pending", "accepted", "merged", "rejected"):
            raise HTTPException(400, "Unknown status.")
        journal = svc.store.read_json(session_id, "journal.json")
        if journal is None:
            raise HTTPException(404, "No journal yet.")
        for p in journal["proposals"]:
            if p["id"] == proposal_id:
                p["review"] = body.status
                if body.entity_uuid:
                    p["entity_uuid"] = body.entity_uuid
                break
        else:
            raise HTTPException(404, "No such proposal.")
        svc.store.write_json(session_id, "journal.json", journal)
        return {"ok": True}

    @app.post("/api/sessions/{session_id}/published", dependencies=[Depends(auth)])
    def published(session_id: str, body: Published):
        svc.store.update(session_id, status="published", journal_uuid=body.journal_uuid)
        if config.get("retention", "delete_audio_after_publish", default=True):
            svc.store.purge_audio(session_id)
        return session_view(session_id)

    from .extras import attach
    attach(app, svc, auth)
    from .setup_api import attach_setup
    attach_setup(app, svc, auth)
    return app
