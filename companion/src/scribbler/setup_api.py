"""Setup endpoints and the companion's own page at http://127.0.0.1:8765.

Two audiences call the same actions:
  /api/setup/*  the Foundry setup wizard, authenticated with the pairing token
  /local/*      the companion's page, served from this PC; requests from any other site are refused
"""
from __future__ import annotations

import threading
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, onboarding

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


class DownloadRequest(BaseModel):
    what: str
    model: str | None = None


class ModelChoice(BaseModel):
    model: str


class PairStart(BaseModel):
    world: str = ""
    user: str = ""


class Toggle(BaseModel):
    enabled: bool


class OpenRequest(BaseModel):
    what: str


def local_only(request: Request) -> None:
    """Allow only this PC's own page (or a local script). Blocks other websites and DNS rebinding."""
    host = request.headers.get("host", "")
    if host.rsplit(":", 1)[0] not in LOCAL_HOSTS:
        raise HTTPException(403, "Open the companion at http://127.0.0.1 on this PC.")
    origin = request.headers.get("origin")
    if origin and origin != f"http://{host}":
        raise HTTPException(403, "Only the companion's own page can do this.")
    site = request.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"):
        raise HTTPException(403, "Only the companion's own page can do this.")


def attach_setup(app: FastAPI, svc, auth) -> None:
    config = svc.config
    pairing = onboarding.Pairing(config)
    claude = onboarding.ClaudeStatus(config)
    downloads = onboarding.Downloads(config, lambda: svc.extra["rag_store"].embedder._load())
    svc.extra.update(pairing=pairing, downloads=downloads, claude=claude)

    def overview(local: bool) -> dict:
        gpu = onboarding.detect_gpu()
        device, compute = onboarding.resolve_device(config)
        current = config.get("whisper", "model")
        recommended = onboarding.recommended_model(gpu)
        choices = [{"id": k, **v, "downloaded": onboarding.whisper_downloaded(config, k),
                    "recommended": k == recommended} for k, v in onboarding.WHISPER_CHOICES.items()]
        notes_provider = config.get("tasks", "notes")
        view = {
            "version": __version__,
            "manifest_url": onboarding.MANIFEST_URL,
            "gpu": gpu,
            "whisper": {"model": current, "device": device, "compute_type": compute,
                        "downloaded": onboarding.whisper_downloaded(config, current),
                        "recommended": recommended, "choices": choices},
            "embeddings": {"model": config.get("rag", "embedding_model"),
                           "downloaded": onboarding.embeddings_downloaded(config)},
            "downloads": downloads.status(),
            "claude": claude.get(),
            "notes": {"provider": notes_provider,
                      "type": (config.get("providers", notes_provider) or {}).get("type")},
            "languages": config.get("whisper", "languages") or [],
            "autostart": onboarding.get_autostart(),
            "connections": pairing.known(),
        }
        if local:
            view.update(data_dir=str(config.data_dir), pending=pairing.pending(), token=config.token,
                        can_autostart=bool(onboarding.app_launcher()), usage=usage_view())
        return view

    def usage_view() -> dict:
        summary = svc.usage.summary()
        for run in summary["runs"]:
            run["session"] = None
            if run.get("session_id"):
                try:
                    s = svc.store.get(run["session_id"])
                    run["session"] = f"Session {s.number}" + (f": {s.title}" if s.title else "")
                except KeyError:  # deleted since
                    pass
        return summary

    # ---- shared setup actions ---------------------------------------------

    def download(body: DownloadRequest):
        return downloads.start(body.what, body.model)

    def choose_model(body: ModelChoice):
        if body.model not in onboarding.WHISPER_CHOICES and not Path(body.model).is_dir():
            raise HTTPException(400, f"Unknown speech model: {body.model}")
        config.update({"whisper": {"model": body.model}})
        svc.transcriber.unload()
        return {"ok": True, "model": body.model}

    def claude_login():
        claude.login()
        return {"ok": True}

    def claude_install():
        claude.install()
        return {"ok": True}

    def claude_refresh():
        return claude.get(fresh=True)

    def overview_route(local: bool):
        def handler():
            return overview(local)
        return handler

    for prefix, dep, local in (("/api/setup", auth, False), ("/local", local_only, True)):
        router = APIRouter(prefix=prefix, dependencies=[Depends(dep)])
        router.add_api_route("/overview", overview_route(local), methods=["GET"])
        router.add_api_route("/download", download, methods=["POST"])
        router.add_api_route("/whisper", choose_model, methods=["POST"])
        router.add_api_route("/claude/login", claude_login, methods=["POST"])
        router.add_api_route("/claude/install", claude_install, methods=["POST"])
        router.add_api_route("/claude/refresh", claude_refresh, methods=["POST"])
        app.include_router(router)

    # ---- pairing: Foundry asks, the page on this PC approves -----------------

    @app.post("/api/pair/request")
    def pair_request(body: PairStart, request: Request):
        req = pairing.request(request.headers.get("origin", ""), body.world, body.user)
        return {"id": req.id, "approve_url": f"/pair/{req.id}"}

    @app.get("/api/pair/request/{rid}")
    def pair_poll(rid: str):
        return pairing.claim(rid)

    local = APIRouter(prefix="/local", dependencies=[Depends(local_only)])

    @local.get("/pair/{rid}")
    def pair_details(rid: str):
        try:
            req = pairing.get(rid)
        except KeyError:
            raise HTTPException(404, "This request expired. Click Connect in Foundry again.") from None
        return {"id": req.id, "origin": req.origin, "world": req.world, "user": req.user, "state": req.state}

    @local.post("/pair/{rid}/approve")
    def pair_approve(rid: str):
        pairing.decide(rid, True)
        return {"ok": True}

    @local.post("/pair/{rid}/deny")
    def pair_deny(rid: str):
        pairing.decide(rid, False)
        return {"ok": True}

    @local.post("/token/reset")
    def token_reset():
        config.rotate_token()
        pairing.forget_all()
        return {"ok": True}

    @local.post("/autostart")
    def autostart(body: Toggle):
        return {"autostart": onboarding.set_autostart(body.enabled)}

    @local.post("/open")
    def open_folder(body: OpenRequest):
        targets = {"data": config.data_dir, "log": config.data_dir / "companion.log"}
        if body.what not in targets:
            raise HTTPException(400, "Open 'data' or 'log'.")
        onboarding.open_path(targets[body.what])
        return {"ok": True}

    @local.post("/quit")
    def quit_app():
        shutdown = getattr(app.state, "shutdown", None)
        if not shutdown:
            raise HTTPException(409, "This companion was started from a script; stop it there.")
        threading.Timer(0.3, shutdown).start()
        return {"ok": True}

    app.include_router(local)

    # ---- the page itself -------------------------------------------------------

    @app.middleware("http")
    async def revalidate_page(request: Request, call_next):
        # The browser checks back each time, so an updated companion shows its new page at once.
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith(("/static/", "/pair/")):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/pair/{rid}", include_in_schema=False)
    def pair_page(rid: str):
        return FileResponse(STATIC / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(STATIC / "icon.ico")
