"""Command line entry point.

    scribbler serve        start the companion in this console (default)
    scribbler-app          start it in the background with a tray icon (what the installer sets up)
    scribbler token        print the pairing token for the Foundry module
    scribbler process ID   transcribe and write notes for a recorded session
    scribbler doctor       check GPU, Whisper, and LLM backends
    scribbler download-models   fetch the speech and search models (the installer runs this)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from logging.handlers import RotatingFileHandler

from . import __version__
from .config import Config, contain_caches


def setup_logging(config: Config, console: bool = True) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if console:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(fmt)
        root.addHandler(stream)
    file = RotatingFileHandler(config.data_dir / "companion.log", maxBytes=5_000_000, backupCount=3,
                               encoding="utf-8")
    file.setFormatter(fmt)
    root.addHandler(file)


def make_server(config: Config, host: str | None = None, port: int | None = None):
    """A uvicorn server for the companion. The page's Quit button and the installer stop it through
    app.state.shutdown."""
    import uvicorn

    from .server import create_app

    app = create_app(config)
    server = uvicorn.Server(uvicorn.Config(app, host=host or config.get("server", "host"),
                                           port=int(port or config.get("server", "port")),
                                           log_level="warning", log_config=None))
    app.state.shutdown = lambda: setattr(server, "should_exit", True)
    return server


def cmd_serve(config: Config, args) -> None:
    server = make_server(config, args.host, args.port)
    print(f"Georgios Scribbler companion {__version__}")
    print(f"Data folder:  {config.data_dir}")
    print(f"Open http://127.0.0.1:{server.config.port}/ to finish setup.")
    print("In Foundry, the Georgios Scribbler setup wizard connects to this companion with one click.")
    server.run()


def cmd_process(config: Config, args) -> None:
    from .server import create_app

    app = create_app(config)
    svc = app.state.svc
    context = svc.store.read_json(args.session_id, "context.json", {}) or {}
    steps = args.steps.split(",")
    from .languages import notes_language
    from .notes import generate_notes, render_journal
    from .transcribe import transcribe_session

    if "transcribe" in steps:
        transcribe_session(svc.store, args.session_id, svc.extra["live"], progress=lambda p, m: print(f"{p:5.0%} {m}"))
    if "notes" in steps:
        session = svc.store.get(args.session_id).model_dump()
        text = (svc.store.dir(args.session_id) / "transcript.txt").read_text(encoding="utf-8")
        provider = svc.registry.for_task("notes")
        notes = generate_notes(provider, context, session, text, progress=lambda p, m: print(f"{p:5.0%} {m}"),
                               language=notes_language(config),
                               on_usage=svc.usage.recorder("notes", provider, args.session_id))
        svc.store.write_json(args.session_id, "notes.json", notes.model_dump())
        transcript = svc.store.read_json(args.session_id, "transcript.json", {})
        svc.store.write_json(args.session_id, "journal.json", render_journal(session, notes, transcript))
        svc.store.update(args.session_id, status="ready", title=notes.title)
    print("done")


def cmd_doctor(config: Config, args) -> None:
    from .llm import Registry
    from .llm.claude_cli import find_claude_binary
    from .transcribe import add_cuda_dll_dirs

    report = {"data_dir": str(config.data_dir)}
    add_cuda_dll_dirs()
    try:
        import ctranslate2
        report["cuda_devices"] = ctranslate2.get_cuda_device_count()
    except Exception as exc:
        report["cuda_devices"] = f"error: {exc}"
    report["claude_cli"] = find_claude_binary(config.get("providers", "subscription", "binary", default="")) or "not found"
    registry = Registry(config)
    report["providers"] = {}
    for name in config.get("providers") or {}:
        try:
            report["providers"][name] = registry.provider(name).describe()
        except Exception as exc:
            report["providers"][name] = f"error: {exc}"
    print(json.dumps(report, indent=2))


def cmd_download_models(config: Config, args) -> None:
    """Fetch the speech model that suits this PC, and the search model, with progress on the console."""
    import os
    import time
    import warnings

    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # one progress line, ours

    from . import onboarding
    from .rag import Embedder

    warnings.filterwarnings("ignore")
    logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
    gpu = onboarding.detect_gpu()
    model = args.model
    if model == "auto":
        # Keep a model the user picked before; otherwise choose for this PC's hardware.
        stored = json.loads(config.path.read_text(encoding="utf-8")).get("whisper", {}).get("model")
        model = stored or onboarding.recommended_model(gpu)
    if model != config.get("whisper", "model"):
        config.update({"whisper": {"model": model}})
    where = f"{gpu['name']} ({gpu['vram_gb']} GB)" if gpu.get("usable") else "the processor"
    label = onboarding.WHISPER_CHOICES.get(model, {}).get("label", "custom")
    print(f"Speech model: {model} ({label.lower()}), running on {where}.")

    embedder = Embedder(config.get("rag", "embedding_model"), config.models_dir / "embeddings")
    downloads = onboarding.Downloads(config, embedder._load)
    jobs = []
    if onboarding.whisper_downloaded(config, model):
        print(f"Speech model {model}: already downloaded.")
    else:
        jobs.append(("whisper", model, f"Speech model {model}"))
    if onboarding.embeddings_downloaded(config):
        print("Search model: already downloaded.")
    else:
        jobs.append(("embeddings", None, "Search model"))

    for what, name, title in jobs:  # one at a time, so the progress line reads cleanly
        downloads.start(what, name)
        while True:
            st = downloads.status()[what]
            if st["total"] and st["done"] > 5e6:
                pct = min(100, st["done"] * 100 // st["total"])
                line = f"{title}: {st['done'] / 1e9:.2f} of {st['total'] / 1e9:.2f} GB ({pct}%)"
            else:
                line = f"{title}: starting..."
            if st["state"] != "running":
                line = f"{title}: done." if st["state"] == "done" else f"{title}: failed: {st['error']}"
            print("\r" + f"{line:<70}", end="" if st["state"] == "running" else "\n", flush=True)
            if st["state"] != "running":
                break
            time.sleep(1)
        if st["state"] == "error":
            raise SystemExit(1)


def cmd_try_languages(config: Config, args) -> None:
    """Transcribe one recording three ways, to pick the best language setting for a table."""
    from .audio import SAMPLE_RATE, decode_to_16k_mono
    from .languages import language_name
    from .transcribe import Transcriber

    audio = decode_to_16k_mono(args.file)
    if audio.size < SAMPLE_RATE:
        raise SystemExit(f"Could not read audio from {args.file}")
    main_lang, second = args.main, args.second
    modes = [
        ("Detect automatically", {"languages": [], "mixed": False}),
        (f"{language_name(main_lang)} only", {"languages": [main_lang], "mixed": False}),
        (f"{language_name(main_lang)} + {language_name(second)}, switching mid-sentence",
         {"languages": [main_lang, second], "mixed": True}),
    ]
    whisper = config.data["whisper"]
    saved = {k: whisper.get(k) for k in ("languages", "mixed", "language")}
    transcriber = Transcriber(config)
    print(f"{args.file}: {audio.size / SAMPLE_RATE:.0f} s of audio\n")
    try:
        whisper["language"] = None
        for label, override in modes:
            whisper.update(override)  # in memory only; the config file is not touched
            segments = transcriber.transcribe_audio(audio, track_id="try", offset=0)
            print(f"== {label}\n{' '.join(s.text for s in segments) or '(nothing recognized)'}\n")
    finally:
        whisper.update(saved)
    print("Pick the one that reads best, then set it under Configure companion > Languages.")


def main() -> None:
    ap = argparse.ArgumentParser(prog="scribbler")
    ap.add_argument("--data-dir", default=None)
    sub = ap.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    sub.add_parser("token")
    proc = sub.add_parser("process")
    proc.add_argument("session_id")
    proc.add_argument("--steps", default="transcribe,notes")
    sub.add_parser("doctor")
    dl = sub.add_parser("download-models", help="download the speech and search models")
    dl.add_argument("--model", default="auto", help="large-v3, turbo or small (default: the best fit for this PC)")
    tryl = sub.add_parser("try-languages", help="transcribe a recording three ways to pick a language setting")
    tryl.add_argument("file")
    tryl.add_argument("--main", default="el", help="the table's main language code (default: el)")
    tryl.add_argument("--second", default="en", help="the other language people mix in (default: en)")
    args = ap.parse_args()

    config = Config(args.data_dir)
    contain_caches(config.data_dir)
    if args.cmd == "token":
        print(config.token)
        return
    setup_logging(config, console=args.cmd != "download-models")
    if args.cmd == "process":
        cmd_process(config, args)
    elif args.cmd == "doctor":
        cmd_doctor(config, args)
    elif args.cmd == "try-languages":
        cmd_try_languages(config, args)
    elif args.cmd == "download-models":
        cmd_download_models(config, args)
    else:
        if args.cmd is None:
            args.host, args.port = None, None
        cmd_serve(config, args)


if __name__ == "__main__":
    main()
