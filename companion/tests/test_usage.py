import contextlib
import json
import time

from fastapi.testclient import TestClient

from scribbler.config import Config
from scribbler.llm import LLMResult, Message, Provider
from scribbler.llm import claude_cli, openai_compat
from scribbler.notes import generate_notes
from scribbler.server import create_app
from scribbler.usage import DAY, UsageLog, normalize

from test_server import NOTES

# Trimmed from a real `claude -p --output-format json` result: Opus answered, Haiku ran Claude Code's own helper call.
CLI_RESULT = {
    "type": "result", "is_error": False, "result": "ok", "total_cost_usd": 0.0165037,
    "usage": {"input_tokens": 2, "cache_creation_input_tokens": 2020, "cache_read_input_tokens": 649, "output_tokens": 4},
    "modelUsage": {
        "claude-haiku-5-5": {"inputTokens": 1174, "outputTokens": 17, "cacheReadInputTokens": 0,
                             "cacheCreationInputTokens": 0, "costUSD": 0.0001259},
        "claude-opus-5-5": {"inputTokens": 2, "outputTokens": 4, "cacheReadInputTokens": 649,
                            "cacheCreationInputTokens": 2020, "costUSD": 0.0163778},
    },
}


class UsageProvider(Provider):
    kind = "fake"

    def complete(self, system, prompt, *, schema=None, max_tokens=32000):
        return LLMResult(text="ok", data=NOTES, usage={"input_tokens": 1000, "output_tokens": 200, "model": "m"})

    def stream(self, system, messages, *, max_tokens=8000, on_usage=None):
        yield "Bram runs the bar."
        if on_usage:
            on_usage({"input_tokens": 300, "cache_read_input_tokens": 5000, "output_tokens": 40, "model": "m"})


def test_normalize_every_backend_shape():
    cli = normalize(claude_cli._usage(CLI_RESULT))
    assert cli == {"input": 1176, "cache_write": 2020, "cache_read": 649, "output": 21,
                   "models": ["claude-opus-5-5", "claude-haiku-5-5"], "cost_usd": 0.016504}
    api = normalize({"input_tokens": 10, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 7,
                     "output_tokens": 3, "model": "claude-opus-5-5"})
    assert api == {"input": 10, "cache_write": 5, "cache_read": 7, "output": 3, "models": ["claude-opus-5-5"],
                   "cost_usd": None}
    oai = normalize({"prompt_tokens": 100, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 60}})
    assert (oai["input"], oai["cache_read"], oai["output"]) == (40, 60, 9)
    assert normalize({}) is None and normalize(None) is None


def test_log_survives_restart_and_a_cut_line(tmp_path):
    p = UsageProvider("subscription", {}, tmp_path)
    log = UsageLog(tmp_path / "usage.jsonl")
    record = log.recorder("notes", p, "s1")
    record({"input_tokens": 1000, "output_tokens": 200})
    record({"input_tokens": 500, "output_tokens": 100})
    log.recorder("assistant", p)({"input_tokens": 50, "output_tokens": 5})
    log.recorder("assistant", p)({})  # backend reported nothing: nothing to record
    with (tmp_path / "usage.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"ts": 1, "run"')  # killed mid-write

    again = UsageLog(tmp_path / "usage.jsonl")
    summary = again.summary()
    assert summary["last_7_days"]["calls"] == 3 and summary["last_7_days"]["total"] == 1855
    assert summary["by_task"]["notes"]["total"] == 1800
    notes_run = [r for r in summary["runs"] if r["task"] == "notes"][0]
    assert notes_run["calls"] == 2 and notes_run["session_id"] == "s1"
    assert again.for_session("s1")["notes"]["calls"] == 2 and again.for_session("nope") is None


def test_weeks_split_on_seven_days(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    p = UsageProvider("subscription", {}, tmp_path)
    log.recorder("notes", p)({"input_tokens": 10, "output_tokens": 0})
    later = time.time() + 8 * DAY
    s = log.summary(now=later)
    assert s["last_7_days"]["calls"] == 0 and s["previous_7_days"]["total"] == 10


def test_a_split_notes_run_is_one_run(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    p = UsageProvider("subscription", {"context": 14_000}, tmp_path)
    transcript = "\n".join(f"[00:{i // 60:02d}:{i % 60:02d}] GM: The bell rings again over the water." for i in range(300))
    generate_notes(p, {}, {"number": 1}, transcript, on_usage=log.recorder("notes", p, "s1"))
    entries = log.entries()
    assert len(entries) >= 3  # at least two parts and the merge
    assert len({e["run"] for e in entries}) == 1 and all(e["session_id"] == "s1" for e in entries)


def test_recording_problems_never_fail_the_call(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    log.path = tmp_path  # a folder: appending to it fails
    log.recorder("notes", UsageProvider("x", {}, tmp_path))({"input_tokens": 1, "output_tokens": 1})


def test_server_records_notes_and_questions(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    svc = app.state.svc
    monkeypatch.setattr(svc.registry, "for_task", lambda task: UsageProvider("subscription", {}, tmp_path))
    monkeypatch.setattr(svc.extra["claude"], "get", lambda fresh=False: {"installed": True, "logged_in": True})
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers["X-Scribbler-Token"] = cfg.token
    sid = c.post("/api/sessions", json={"world_id": "w1"}).json()["id"]
    svc.store.write_text(sid, "transcript.txt", "[00:00:01] GM: Hello")
    svc.store.write_json(sid, "transcript.json", {"participants": {}, "turns": []})
    c.post(f"/api/sessions/{sid}/process", json={"steps": ["notes"]})
    for _ in range(50):
        if c.get(f"/api/sessions/{sid}").json()["status"] in ("ready", "error"):
            break
        time.sleep(0.1)

    r = c.post("/api/assistant/chat", json={"world_id": "w1", "messages": [{"role": "user", "content": "Who is Bram?"}],
                                            "use_rag": False, "session_id": sid})
    events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    assert events[-1]["usage"]["cache_read"] == 5000

    view = c.get(f"/api/sessions/{sid}").json()["usage"]
    assert view["notes"]["total"] == 1200 and view["assistant"]["total"] == 5340 and view["all"]["calls"] == 2
    assert c.get("/api/usage").json()["last_7_days"]["total"] == 6540
    page = c.get("/local/overview").json()["usage"]
    assert {r["session"] for r in page["runs"]} == {"Session 1: The Drowned Bell"}


class FakeProc:
    def __init__(self, lines):
        self.stdout = iter(lines)
        self.stdin = self
        self.code = None

    def write(self, _text):
        pass

    def close(self):
        pass

    def wait(self, timeout=None):
        self.code = 0

    def poll(self):
        return self.code

    def kill(self):
        pass


def test_cli_stream_reports_usage(tmp_path, monkeypatch):
    lines = [json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                                                            "delta": {"type": "text_delta", "text": "ok"}}}),
             json.dumps(CLI_RESULT)]
    monkeypatch.setattr(claude_cli, "find_claude_binary", lambda _configured="": "claude.exe")
    monkeypatch.setattr(claude_cli.subprocess, "Popen", lambda *a, **k: FakeProc(lines))
    seen = []
    provider = claude_cli.ClaudeCLIProvider("subscription", {}, tmp_path)
    assert "".join(provider.stream("sys", [Message("user", "hi")], on_usage=seen.append)) == "ok"
    assert normalize(seen[0])["input"] == 1176


def test_openai_stream_reads_usage_from_the_last_chunk(tmp_path, monkeypatch):
    chunks = [{"choices": [{"delta": {"content": "Hel"}}]}, {"choices": [{"delta": {"content": "lo"}}]},
              {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 2}}]

    class Response:
        status_code = 200

        def iter_lines(self):
            yield from (f"data: {json.dumps(c)}" for c in chunks)
            yield "data: [DONE]"

    @contextlib.contextmanager
    def fake_stream(*_a, **_k):
        yield Response()

    monkeypatch.setattr(openai_compat.httpx, "stream", fake_stream)
    seen = []
    provider = openai_compat.OpenAICompatProvider("local", {"base_url": "http://x/v1", "model": "qwen"}, tmp_path)
    assert "".join(provider.stream("sys", [Message("user", "hi")], on_usage=seen.append)) == "Hello"
    assert normalize(seen[0]) == {"input": 12, "cache_write": 0, "cache_read": 0, "output": 2, "models": ["qwen"],
                                  "cost_usd": None}
