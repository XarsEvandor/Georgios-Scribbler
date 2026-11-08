"""A local GGUF model file, served by llama.cpp's ``llama-server``.

Give the provider a model path; the companion starts llama-server on demand,
waits for it to load, and then talks to it like any OpenAI-compatible endpoint.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx

from .base import LLMError
from .openai_compat import OpenAICompatProvider


def find_llama_server(configured: str, data_dir: Path) -> str | None:
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("llama-server")
    if found:
        return found
    for candidate in sorted((Path(data_dir) / "llama.cpp").glob("**/llama-server*")):
        if candidate.suffix in (".exe", ""):
            return str(candidate)
    return None


class LlamaServerProvider(OpenAICompatProvider):
    kind = "llama_server"

    _lock = threading.Lock()

    def __init__(self, name, settings, data_dir):
        super().__init__(name, settings, data_dir)
        self._proc: subprocess.Popen | None = None
        self._log_path = Path(data_dir) / f"llama-server-{name}.log"

    @property
    def max_input_tokens(self) -> int:
        return int(self.settings.get("context", 16384))

    def base_url(self) -> str:
        return f"http://127.0.0.1:{int(self.settings.get('port', 8766))}/v1"

    def model_name(self) -> str:
        return Path(self.settings.get("model_path") or "local").stem

    def _healthy(self) -> bool:
        try:
            r = httpx.get(self.base_url().removesuffix("/v1") + "/health", timeout=2)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    def ensure_running(self) -> None:
        with self._lock:
            if self._proc and self._proc.poll() is None and self._healthy():
                return
            model_path = self.settings.get("model_path") or ""
            if not Path(model_path).is_file():
                raise LLMError(f"Model file not found: {model_path or '(not set)'}")
            exe = find_llama_server(self.settings.get("server_binary", ""), self.data_dir)
            if not exe:
                raise LLMError("llama-server not found. Install llama.cpp or set its path in the provider settings.")
            if self._healthy():  # something already serves this port; reuse it
                return
            args = [exe, "-m", model_path, "--host", "127.0.0.1", "--port", str(int(self.settings.get("port", 8766))),
                    "-c", str(self.max_input_tokens), "-ngl", str(int(self.settings.get("gpu_layers", 99))), "--jinja"]
            log = self._log_path.open("ab")
            self._proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.time() + float(self.settings.get("startup_timeout", 300))
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    raise LLMError(f"llama-server exited during startup. See {self._log_path}")
                if self._healthy():
                    return
                time.sleep(1.0)
            raise LLMError(f"llama-server did not become ready in time. See {self._log_path}")

    def complete(self, system, prompt, *, schema=None, max_tokens=32000):
        self.ensure_running()
        return super().complete(system, prompt, schema=schema, max_tokens=max_tokens)

    def stream(self, system, messages, *, max_tokens=8000, on_usage=None):
        self.ensure_running()
        yield from super().stream(system, messages, max_tokens=max_tokens, on_usage=on_usage)

    def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None

    def describe(self) -> str:
        return f"Local model {self.model_name()} (llama-server)"
