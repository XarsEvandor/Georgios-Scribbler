"""Companion configuration.

Config lives in ``<data_dir>/config.json``. Secrets (API keys, the pairing token)
only ever live here; the Foundry module never stores them.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

SECRET_KEYS = {"api_key"}
MASK_PREFIX = "****"

DEFAULT_CONFIG: dict[str, Any] = {
    "server": {"host": "127.0.0.1", "port": 8765, "token": ""},
    "whisper": {
        "model": "large-v3",
        # Audio is transcribed during the session: every live_batch_seconds when the world's
        # "Live transcript" setting is on, every rolling_minutes when it is off.
        "live_batch_seconds": 30,
        "rolling_minutes": 10,
        # "auto" picks the NVIDIA GPU when its libraries are installed, the processor otherwise.
        "device": "auto",
        "compute_type": "auto",
        "language": None,
        # The table's languages, main first; empty = detect automatically. "mixed": people switch
        # languages mid-sentence, so Whisper re-detects every 30 seconds and gets a bilingual hint.
        "languages": [],
        "mixed": True,
        "beam_size": 5,
        # Batched mode is faster but misplaces words at speaker changes; sequential is the default.
        "batched": False,
        "batch_size": 8,
    },
    # Named provider instances. Tasks below point at these names.
    "providers": {
        "subscription": {"type": "claude_cli", "binary": "", "model": "opus"},
        "anthropic": {"type": "anthropic", "api_key": "", "model": "claude-opus-5-5"},
        "openai": {"type": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key": "", "model": ""},
        "local": {
            "type": "llama_server",
            "model_path": "",
            "server_binary": "",
            "context": 16384,
            "gpu_layers": 99,
            "port": 8766,
        },
    },
    "tasks": {"notes": "subscription", "assistant": "subscription", "live": "subscription"},
    # Language the notes are written in (a code like "el"); "" = the table's main language.
    "notes": {"language": ""},
    "assistant": {"live_context_minutes": 20, "max_retrieved_chunks": 12},
    "rag": {
        # Multilingual and fast on CPU. For better recall try "intfloat/multilingual-e5-large" (2.2 GB).
        "embedding_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "pdf_folders": [],
        "chunk_chars": 900,
        "chunk_overlap": 150,
    },
    "capture": {"loopback_process": "Discord.exe", "loopback_enabled": False},
    # Raw audio is deleted as soon as it is decoded; keep_raw_audio keeps it until the journal is published.
    "retention": {"keep_raw_audio": False, "delete_audio_after_publish": True},
}


def default_data_dir() -> Path:
    env = os.environ.get("GS_DATA_DIR")
    if env:
        return Path(env)
    base = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share"))
    path = base / "GeorgiosScribbler"
    legacy = base / "GeorgesScribbler"  # the folder's name up to 0.2.0, as George's Scribbler
    if legacy.is_dir() and not path.exists():
        try:
            legacy.rename(path)  # same drive, so instant even with gigabytes of models
        except OSError:
            return legacy  # something still has it open; move it on a later start
    return path


def contain_caches(data_dir: Path) -> None:
    """Keep the libraries' own caches and logs in our folder, so uninstalling leaves nothing behind.
    Call before anything imports huggingface_hub."""
    cache = Path(data_dir) / "cache"
    os.environ["HF_HOME"] = str(cache / "huggingface")  # Hugging Face's token, download logs and xet cache
    os.environ["CUDA_CACHE_PATH"] = str(cache / "nvidia")  # CUDA's compiled-kernel cache
    # Temp files too, ours and those of the programs we start (Claude Code, llama-server).
    tmp = cache / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = str(tmp)
    tempfile.tempdir = None  # make Python look again


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def diff_from(base: dict, data: dict) -> dict:
    out = {}
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            sub = diff_from(base[key], value)
            if sub:
                out[key] = sub
        elif key not in base or base[key] != value:
            out[key] = copy.deepcopy(value)
    return out


def mask_secret(value: str) -> str:
    if not value:
        return ""
    return MASK_PREFIX + value[-4:]


def _walk_mask(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: (mask_secret(v) if k in SECRET_KEYS and isinstance(v, str) else _walk_mask(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk_mask(v) for v in node]
    return node


def _walk_keep_secrets(incoming: Any, current: Any) -> Any:
    """Drop masked or missing secrets from an update so the stored value survives."""
    if isinstance(incoming, dict):
        out = {}
        for k, v in incoming.items():
            cur = current.get(k) if isinstance(current, dict) else None
            if k in SECRET_KEYS and isinstance(v, str) and v.startswith(MASK_PREFIX):
                if cur is not None:
                    out[k] = cur
                continue
            out[k] = _walk_keep_secrets(v, cur)
        return out
    return incoming


class Config:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "config.json"
        self._lock = threading.Lock()
        self.data = self._load()

    def _load(self) -> dict:
        stored = {}
        if self.path.exists():
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        data = deep_merge(DEFAULT_CONFIG, stored)
        if "providers" in stored:  # the user's provider list wins whole, so removed ones stay removed
            data["providers"] = copy.deepcopy(stored["providers"])
        if not data["server"]["token"]:
            data["server"]["token"] = secrets.token_urlsafe(24)
            self._write(data)
        return data

    def _write(self, data: dict) -> None:
        """Persist only what differs from the defaults, so improved defaults reach existing installs."""
        stored = diff_from(DEFAULT_CONFIG, data)
        stored["providers"] = data["providers"]
        from . import fsutil
        fsutil.write_atomic(self.path, json.dumps(stored, indent=2))

    def save(self) -> None:
        with self._lock:
            self._write(self.data)

    @property
    def token(self) -> str:
        return self.data["server"]["token"]

    def rotate_token(self) -> str:
        """Issue a new pairing token. Every connected Foundry browser has to connect again."""
        with self._lock:
            self.data["server"]["token"] = secrets.token_urlsafe(24)
            self._write(self.data)
        return self.token

    def get(self, *keys: str, default: Any = None) -> Any:
        node: Any = self.data
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def public_view(self) -> dict:
        """Config as the module may see it: secrets masked, token hidden."""
        view = _walk_mask(self.data)
        view["server"] = {k: v for k, v in view["server"].items() if k != "token"}
        return view

    def update(self, incoming: dict) -> dict:
        incoming = copy.deepcopy(incoming)
        incoming.pop("server", None)  # host/port/token only change by editing the file
        incoming = _walk_keep_secrets(incoming, self.data)
        with self._lock:
            merged = deep_merge(self.data, incoming)
            # A provider removed by the client stays removed.
            if "providers" in incoming:
                merged["providers"] = {k: merged["providers"][k] for k in incoming["providers"]}
            self.data = merged
            self._write(self.data)
        return self.public_view()

    @property
    def sessions_dir(self) -> Path:
        p = self.data_dir / "sessions"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def models_dir(self) -> Path:
        p = self.data_dir / "models"
        p.mkdir(parents=True, exist_ok=True)
        return p
