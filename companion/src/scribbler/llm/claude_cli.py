"""Claude through your Claude subscription, via the Claude Code CLI in headless mode.

The companion never touches the subscription's credentials. It runs the
``claude`` binary you are logged into, with ``--safe-mode`` (no CLAUDE.md,
skills, plugins or hooks), no tools, and no saved session.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Iterator

from .base import LLMError, LLMResult, Message, Provider, parse_json_loose, render_conversation


def find_claude_binary(configured: str = "") -> str | None:
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    candidates = [home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude"]
    for pattern in (str(home / ".vscode" / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / "claude*"),
                    str(home / ".cursor" / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / "claude*")):
        # Newest extension version last after a natural sort on the version part.
        candidates += sorted((Path(p) for p in glob.glob(pattern)), key=lambda p: _version_key(p.parts[-4]))[::-1]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def stdin_payload(messages: list[Message]) -> str:
    """What the CLI reads: the conversation as text, or, with pictures, one stream-json user message
    whose content is the pictures and then that text."""
    text = render_conversation(messages)
    images = [img for m in messages for img in m.images]
    if not images:
        return text
    content = [{"type": "image", "source": {"type": "base64", "media_type": img["media_type"], "data": img["data"]}}
               for img in images]
    content.append({"type": "text", "text": text})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"


def _usage(result: dict) -> dict:
    """Token report from Claude Code's result: per-model counts and the API list-price equivalent."""
    return {**(result.get("usage") or {}), "model_usage": result.get("modelUsage") or {},
            "total_cost_usd": result.get("total_cost_usd")}


def _version_key(folder: str) -> tuple:
    version = folder.split("-")[2] if folder.count("-") >= 2 else "0"
    return tuple(int(x) if x.isdigit() else 0 for x in version.split("."))


class ClaudeCLIProvider(Provider):
    kind = "claude_cli"

    @property
    def max_input_tokens(self) -> int:
        return int(self.settings.get("context", 180_000))

    def _binary(self) -> str:
        exe = find_claude_binary(self.settings.get("binary", ""))
        if not exe:
            raise LLMError("Claude Code CLI not found. Install Claude Code and log in, or set the binary path.")
        return exe

    def _workdir(self) -> Path:
        p = Path(self.data_dir) / "llm-work"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _base_args(self, system_file: str) -> list[str]:
        args = [self._binary(), "-p", "--safe-mode", "--tools", "", "--no-session-persistence",
                "--model", self.settings.get("model") or "opus", "--system-prompt-file", system_file]
        if self.settings.get("effort"):
            args += ["--effort", self.settings["effort"]]
        return args

    def _system_file(self, system: str) -> str:
        fd, path = tempfile.mkstemp(prefix="gs-system-", suffix=".md", dir=self._workdir())
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(system)
        return path

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 max_tokens: int = 32000) -> LLMResult:
        system_file = self._system_file(system)
        try:
            args = self._base_args(system_file) + ["--output-format", "json"]
            if schema:
                args += ["--json-schema", json.dumps(schema)]
            proc = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  cwd=self._workdir(), timeout=int(self.settings.get("timeout", 1800)),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise LLMError("Claude CLI timed out.") from exc
        finally:
            Path(system_file).unlink(missing_ok=True)
        try:
            out = json.loads(proc.stdout)
        except ValueError as exc:
            detail = (proc.stderr or proc.stdout).strip()[:800]
            raise LLMError(f"Claude CLI failed (exit {proc.returncode}): {detail}") from exc
        if out.get("is_error"):
            raise LLMError(f"Claude CLI error: {out.get('result') or out.get('subtype')}")
        text = out.get("result") or ""
        data = out.get("structured_output")
        if schema and data is None:
            data = parse_json_loose(text)
        return LLMResult(text=text, data=data, usage=_usage(out))

    def stream(self, system: str, messages: list[Message], *, max_tokens: int = 8000,
               on_usage: Callable[[dict], None] | None = None) -> Iterator[str]:
        system_file = self._system_file(system)
        args = self._base_args(system_file) + ["--output-format", "stream-json", "--verbose",
                                               "--include-partial-messages"]
        images = [img for m in messages for img in m.images]
        if images:
            # Pictures go in as content blocks of one JSON user message, the conversation after them.
            args += ["--input-format", "stream-json"]
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", cwd=self._workdir(),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            proc.stdin.write(stdin_payload(messages))
            proc.stdin.close()
            streamed = False
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except ValueError:
                    continue
                if evt.get("type") == "stream_event":
                    inner = evt.get("event") or {}
                    delta = inner.get("delta") or {}
                    if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                        streamed = True
                        yield delta.get("text", "")
                elif evt.get("type") == "result":
                    if on_usage:  # a failed answer still used tokens
                        on_usage(_usage(evt))
                    if evt.get("is_error"):
                        raise LLMError(f"Claude CLI error: {evt.get('result') or evt.get('subtype')}")
                    if not streamed and evt.get("result"):
                        yield evt["result"]
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
            Path(system_file).unlink(missing_ok=True)

    def describe(self) -> str:
        return f"Claude subscription via Claude Code ({self.settings.get('model') or 'opus'})"
