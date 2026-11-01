"""First-run setup: hardware checks, model downloads, Claude sign-in, Foundry pairing and autostart.

The companion's own page (http://127.0.0.1:8765) and the setup wizard in Foundry read the same
``overview()`` and call the same actions.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import fsutil
from .config import Config
from .llm.claude_cli import find_claude_binary

log = logging.getLogger(__name__)

REPO = "XarsEvandor/Georgios-Scribbler"
MANIFEST_URL = f"https://github.com/{REPO}/releases/latest/download/module.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)

# Speech models offered during setup, best first. Download sizes come from Hugging Face.
WHISPER_CHOICES = {
    "large-v3": {"label": "Best quality", "gb": 3.09, "min_vram_gb": 6},
    "turbo": {"label": "Faster, nearly as accurate", "gb": 1.62, "min_vram_gb": 3},
    "small": {"label": "Light and quick, less accurate", "gb": 0.49, "min_vram_gb": 0},
}
# The files faster-whisper fetches for a model.
WHISPER_FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]


# ---- hardware -----------------------------------------------------------

_gpu: dict | None = None


def detect_gpu() -> dict:
    """NVIDIA GPU name, memory, and whether CTranslate2 can use it. Cached for the process."""
    global _gpu
    if _gpu is not None:
        return _gpu
    info: dict = {"name": None, "vram_gb": None, "cuda": False, "cuda_libs": False}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
            first = out.stdout.strip().splitlines()[0]
            name, memory = first.rsplit(",", 1)
            info["name"], info["vram_gb"] = name.strip(), round(int(memory.strip()) / 1024, 1)
        except Exception as exc:
            log.info("nvidia-smi gave no GPU: %s", exc)
    try:
        from .transcribe import add_cuda_dll_dirs
        add_cuda_dll_dirs()
        import ctranslate2
        info["cuda"] = ctranslate2.get_cuda_device_count() > 0
    except Exception as exc:
        log.info("CUDA check failed: %s", exc)
    try:
        import nvidia.cublas  # noqa: F401  (installed with the "cuda" extra)
        info["cuda_libs"] = True
    except ImportError:
        info["cuda_libs"] = sys.platform != "win32"  # Linux installs bring their own CUDA
    info["usable"] = info["cuda"] and info["cuda_libs"]
    _gpu = info
    return info


def resolve_device(config: Config) -> tuple[str, str]:
    """The Whisper device and compute type to use, resolving "auto"."""
    w = config.get("whisper")
    device = w.get("device") or "auto"
    if device == "auto":
        device = "cuda" if detect_gpu()["usable"] else "cpu"
    compute = w.get("compute_type") or "auto"
    if device != "cuda":
        compute = "int8"
    elif compute == "auto":
        compute = "float16"
    return device, compute


def recommended_model(gpu: dict) -> str:
    if not gpu.get("usable"):
        return "turbo"
    vram = gpu.get("vram_gb") or 0
    return "large-v3" if vram >= WHISPER_CHOICES["large-v3"]["min_vram_gb"] else "turbo"


# ---- model files ----------------------------------------------------------

def whisper_repo(name: str) -> str | None:
    try:
        from faster_whisper.utils import _MODELS
    except Exception:
        _MODELS = {}
    return _MODELS.get(name) or (name if "/" in name else None)


def _repo_dir(root: Path, repo: str) -> Path:
    return root / ("models--" + repo.replace("/", "--"))


def _snapshot_has(root: Path, repo: str, pattern: str) -> bool:
    snaps = _repo_dir(root, repo) / "snapshots"
    return snaps.is_dir() and any(snaps.glob(f"*/{pattern}"))


def _bytes_on_disk(folder: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(folder):
        for f in files:
            p = Path(dirpath) / f
            try:
                if not p.is_symlink():
                    total += p.stat().st_size
            except OSError:
                pass
    return total


def whisper_downloaded(config: Config, name: str) -> bool:
    if Path(name).is_dir():
        return (Path(name) / "model.bin").exists()
    repo = whisper_repo(name)
    return bool(repo) and _snapshot_has(config.models_dir / "whisper", repo, "model.bin")


def embedding_repo(model: str) -> tuple[str | None, float]:
    try:
        from fastembed import TextEmbedding
        for m in TextEmbedding.list_supported_models():
            if m["model"] == model:
                return (m.get("sources") or {}).get("hf"), float(m.get("size_in_GB") or 0.3)
    except Exception as exc:
        log.info("fastembed model list unavailable: %s", exc)
    return None, 0.3


def embeddings_downloaded(config: Config) -> bool:
    repo, _gb = embedding_repo(config.get("rag", "embedding_model"))
    return bool(repo) and _snapshot_has(config.models_dir / "embeddings", repo, "*.onnx")


class Downloads:
    """Background model downloads with byte-level progress for the setup screens."""

    def __init__(self, config: Config, embedder_loader):
        self.config = config
        self.embedder_loader = embedder_loader  # () -> None, loads (and so downloads) the embedding model
        self.state: dict[str, dict] = {}
        self._lock = threading.Lock()

    def status(self) -> dict:
        with self._lock:
            return {k: dict(v) for k, v in self.state.items()}

    def start(self, what: str, model: str | None = None) -> dict:
        if what not in ("whisper", "embeddings"):
            raise ValueError("Download 'whisper' or 'embeddings'.")
        with self._lock:
            current = self.state.get(what)
            if current and current["state"] == "running":
                return dict(current)
            model = model or (self.config.get("whisper", "model") if what == "whisper"
                              else self.config.get("rag", "embedding_model"))
            self.state[what] = {"state": "running", "model": model, "done": 0, "total": 0, "error": None}
        threading.Thread(target=self._run, args=(what, model), name=f"download-{what}", daemon=True).start()
        return self.status()[what]

    def _set(self, what: str, **changes) -> None:
        with self._lock:
            self.state[what].update(changes)

    def _watch(self, what: str, folder: Path, stop: threading.Event) -> None:
        while not stop.wait(0.5):
            self._set(what, done=_bytes_on_disk(folder))

    def _run(self, what: str, model: str) -> None:
        stop = threading.Event()
        try:
            if what == "whisper":
                repo = whisper_repo(model)
                if not repo:
                    raise ValueError(f"Unknown speech model: {model}")
                root = self.config.models_dir / "whisper"
                self._set(what, total=self._repo_size(repo, WHISPER_FILES))
                threading.Thread(target=self._watch, args=(what, _repo_dir(root, repo), stop), daemon=True).start()
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from faster_whisper.utils import download_model
                download_model(model, cache_dir=str(root))
            else:
                repo, gb = embedding_repo(model)
                root = self.config.models_dir / "embeddings"
                self._set(what, total=int(gb * 1e9))
                if repo:
                    threading.Thread(target=self._watch, args=(what, _repo_dir(root, repo), stop), daemon=True).start()
                self.embedder_loader()
            stop.set()
            with self._lock:
                st = self.state[what]
                st.update(state="done", done=max(st["done"], st["total"]))
            log.info("downloaded %s model %s", what, model)
        except Exception as exc:
            stop.set()
            log.exception("download of %s failed", what)
            self._set(what, state="error", error=str(exc))

    @staticmethod
    def _repo_size(repo: str, patterns: list[str]) -> int:
        try:
            from huggingface_hub import HfApi
            info = HfApi().model_info(repo, files_metadata=True)
            return sum(s.size or 0 for s in info.siblings
                       if any(fnmatch.fnmatch(s.rfilename, p) for p in patterns))
        except Exception as exc:
            log.info("could not size %s: %s", repo, exc)
            return 0


# ---- Claude Code (the subscription backend) -------------------------------

class ClaudeStatus:
    """Is the Claude Code CLI installed and signed in? Cached briefly; the setup pages poll."""

    TTL = 20.0

    def __init__(self, config: Config):
        self.config = config
        self._cache: tuple[float, dict] | None = None

    def _configured_binary(self) -> str:
        for p in (self.config.get("providers") or {}).values():
            if p.get("type") == "claude_cli" and p.get("binary"):
                return p["binary"]
        return ""

    def get(self, fresh: bool = False) -> dict:
        if not fresh and self._cache and time.time() - self._cache[0] < self.TTL:
            return self._cache[1]
        exe = find_claude_binary(self._configured_binary())
        status: dict = {"installed": bool(exe), "logged_in": False}
        if exe:
            try:
                out = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True,
                                     timeout=20, creationflags=NO_WINDOW)
                data = json.loads(out.stdout or "{}")
                status.update(logged_in=bool(data.get("loggedIn")), method=data.get("authMethod"),
                              plan=data.get("subscriptionType"))
            except Exception as exc:
                status.update(logged_in=None, error=f"Couldn't ask Claude Code: {exc}")
        self._cache = (time.time(), status)
        return status

    def login(self) -> None:
        """Open a console window running the official sign-in, which continues in the browser."""
        exe = find_claude_binary(self._configured_binary())
        if not exe:
            raise ValueError("Install Claude Code first.")
        subprocess.Popen([exe, "auth", "login", "--claudeai"], creationflags=NEW_CONSOLE)
        self._cache = None

    def install(self) -> None:
        """Run Anthropic's official installer in a visible PowerShell window, then sign in."""
        if sys.platform != "win32":
            raise ValueError("Install Claude Code from https://code.claude.com/docs/en/setup.")
        script = (
            "Write-Host 'Installing Claude Code with the official installer from claude.ai...';"
            "irm https://claude.ai/install.ps1 | iex;"
            "Write-Host ''; Write-Host 'Signing in. Your browser opens; choose your Claude account.';"
            "& \"$env:USERPROFILE\\.local\\bin\\claude.exe\" auth login --claudeai;"
            "Write-Host ''; Read-Host 'Done. Press Enter to close this window'"
        )
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                         creationflags=NEW_CONSOLE)
        self._cache = None


# ---- start with Windows ----------------------------------------------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "GeorgiosScribbler"


def app_launcher() -> str | None:
    """The windowless launcher the installer puts next to this Python (scribbler-app.exe)."""
    exe = Path(sys.executable).parent / "scribbler-app.exe"
    return str(exe) if exe.exists() else None


def get_autostart() -> bool | None:
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool | None:
    if sys.platform != "win32":
        raise ValueError("Start with Windows is only available on Windows.")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            launcher = app_launcher()
            if not launcher:
                raise ValueError("Start with Windows needs the installed app. Run the installer first.")
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, f'"{launcher}" --background')
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
    return get_autostart()


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606  (opens Explorer or the default viewer)
    else:
        subprocess.Popen(["xdg-open" if sys.platform.startswith("linux") else "open", str(path)])


# ---- pairing ---------------------------------------------------------------

@dataclass
class PairRequest:
    id: str
    origin: str
    world: str
    user: str
    created: float = field(default_factory=time.time)
    state: str = "pending"  # pending, approved, denied


class Pairing:
    """One-click pairing: Foundry asks, the person at this PC approves on the companion's page,
    and Foundry collects the token. Nobody copies tokens around."""

    TTL = 600
    MAX_PENDING = 20

    def __init__(self, config: Config):
        self.config = config
        self.path = config.data_dir / "pairings.json"
        self._requests: dict[str, PairRequest] = {}
        self._lock = threading.Lock()

    def _purge(self) -> None:
        cutoff = time.time() - self.TTL
        for rid in [r for r, req in self._requests.items() if req.created < cutoff]:
            del self._requests[rid]

    def request(self, origin: str, world: str, user: str) -> PairRequest:
        with self._lock:
            self._purge()
            if sum(r.state == "pending" for r in self._requests.values()) >= self.MAX_PENDING:
                raise ValueError("Too many connection requests are waiting. Try again in a few minutes.")
            req = PairRequest(secrets.token_urlsafe(16), origin[:200] or "unknown", world[:120], user[:80])
            self._requests[req.id] = req
            return req

    def get(self, rid: str) -> PairRequest:
        with self._lock:
            self._purge()
            return self._requests[rid]

    def pending(self) -> list[dict]:
        with self._lock:
            self._purge()
            return [asdict(r) for r in self._requests.values() if r.state == "pending"]

    def decide(self, rid: str, approve: bool) -> None:
        with self._lock:
            req = self._requests[rid]
            req.state = "approved" if approve else "denied"
            if approve:
                self._remember(req)

    def claim(self, rid: str) -> dict:
        """What Foundry sees when it polls. The token leaves exactly once, after approval."""
        with self._lock:
            self._purge()
            req = self._requests.get(rid)
            if req is None:
                return {"state": "expired"}
            if req.state == "pending":
                return {"state": "pending"}
            del self._requests[rid]
            if req.state == "denied":
                return {"state": "denied"}
            return {"state": "approved", "token": self.config.token}

    def known(self) -> list[dict]:
        try:
            return json.loads(fsutil.read_text(self.path))
        except (FileNotFoundError, ValueError):
            return []

    def _remember(self, req: PairRequest) -> None:
        entries = [e for e in self.known() if (e["origin"], e["world"]) != (req.origin, req.world)]
        entries.append({"origin": req.origin, "world": req.world, "user": req.user,
                        "at": time.strftime("%Y-%m-%d %H:%M")})
        fsutil.write_atomic(self.path, json.dumps(entries[-20:], indent=2))

    def forget_all(self) -> None:
        with self._lock:
            self._requests.clear()
            self.path.unlink(missing_ok=True)
