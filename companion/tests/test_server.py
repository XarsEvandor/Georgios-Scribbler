import time

import pytest
from fastapi.testclient import TestClient

from scribbler.config import Config
from scribbler.llm import LLMResult, Provider
from scribbler.notes.render import render_journal, to_html
from scribbler.notes.schema import SessionNotes
from scribbler.server import create_app

NOTES = {
    "title": "The Drowned Bell", "tagline": "Bells ring under the sea.",
    "recap": "The party met [[Bram]] at [[The Gilded Eel]].", "gm_notes": "<script>x</script> Bram lies.",
    "scenes": [{"title": "Tavern", "start": "00:00:00", "end": "00:10:00", "location": "[[The Gilded Eel]]",
                "summary": "Talk.", "key_events": ["Met [[Bram]] [00:01:00]"]}],
    "quotes": [{"speaker": "Thalia (Maria)", "text": "Show me the gold.", "timestamp": "00:02:00", "context": ""}],
    "loot": [{"item": "50 gp", "recipient": "Thalia", "notes": ""}],
    "threads": [{"thread": "Find the key", "status": "new", "notes": ""}],
    "rulings": [], "next_session": ["Follow the hooded figure"],
    "entities": [{"type": "npc", "name": "Bram", "aliases": [], "existing_id": "", "summary": "A dwarf.",
                  "facts": ["Runs the bar [00:01:00]"], "status": "alive", "relationships": [], "gm_only": False}],
}


class FakeProvider(Provider):
    kind = "fake"

    def complete(self, system, prompt, *, schema=None, max_tokens=32000):
        return LLMResult(text="ok", data=NOTES)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    svc = app.state.svc
    monkeypatch.setattr(svc.registry, "for_task", lambda task: FakeProvider("fake", {}, tmp_path))
    c = TestClient(app)
    c.headers["X-Scribbler-Token"] = cfg.token
    return c, svc


def test_auth_required(tmp_path):
    cfg = Config(tmp_path)
    c = TestClient(create_app(cfg))
    assert c.get("/api/health").json()["paired"] is False
    assert c.get("/api/health", headers={"X-Scribbler-Token": cfg.token}).json()["paired"] is True
    assert c.get("/api/sessions").status_code == 401
    assert c.get("/api/sessions", headers={"X-Scribbler-Token": "nope"}).status_code == 401


def test_private_network_preflight(client):
    c, _ = client
    r = c.options("/api/sessions", headers={"Origin": "https://foundry.example", "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Private-Network": "true"})
    assert r.headers.get("access-control-allow-private-network") == "true"


def test_session_flow_with_notes(client):
    c, svc = client
    s = c.post("/api/sessions", json={"world_id": "w1", "world_title": "Wallachia", "participants": [
        {"track_id": "gm", "user_id": "gm", "user_name": "Giorgos", "is_gm": True}]}).json()
    sid = s["id"]
    r = c.post(f"/api/sessions/{sid}/audio/gm/seg1?seq=0&start_ms={s['started_at']}", content=b"\x1aE\xdf\xa3abc")
    assert r.status_code == 200 and r.json()["chunks"] == 1
    assert c.get(f"/api/sessions/{sid}").json()["tracks"]["gm"]["bytes"] == 7

    # Skip real transcription: write a transcript and only run the notes step.
    svc.store.write_text(sid, "transcript.txt", "[00:00:01] GM (Giorgos): Hello")
    svc.store.write_json(sid, "transcript.json", {"participants": {}, "turns": []})
    r = c.post(f"/api/sessions/{sid}/process", json={"steps": ["notes"], "context": {"glossary": ["Bram"]}})
    assert r.status_code == 200
    for _ in range(50):
        status = c.get(f"/api/sessions/{sid}").json()["status"]
        if status in ("ready", "error"):
            break
        time.sleep(0.1)
    view = c.get(f"/api/sessions/{sid}").json()
    assert view["status"] == "ready", view.get("error")
    # Uploads stop once the session is no longer recording.
    assert c.post(f"/api/sessions/{sid}/audio/gm/seg1?seq=1&start_ms=0", content=b"x").status_code == 409

    journal = c.get(f"/api/sessions/{sid}/journal").json()
    assert journal["journal_name"].startswith("S001")
    assert "&lt;script" in journal["pages"][2]["html"]
    assert journal["proposals"][0]["name"] == "Bram"
    assert c.post(f"/api/sessions/{sid}/proposals/p1", json={"status": "accepted",
                                                             "entity_uuid": "JournalEntry.x"}).status_code == 200
    proposal = c.get(f"/api/sessions/{sid}/journal").json()["proposals"][0]
    assert proposal["review"] == "accepted" and proposal["status"] == "alive"

    r = c.post(f"/api/sessions/{sid}/published", json={"journal_uuid": "JournalEntry.abc"}).json()
    assert r["status"] == "published" and r["audio_purged"] is True
    assert not (svc.store.dir(sid) / "audio").exists()


def test_ready_waits_for_the_index(client):
    """Foundry publishes on "ready", so the session must not still be indexing or show old progress then."""
    c, svc = client
    seen = {}

    class Indexer:
        def index_session(self, session_id):
            s = svc.store.get(session_id)
            seen.update(status=s.status, message=s.progress.message, title=s.title)
            return 0

    svc.extra["rag"] = Indexer()
    sid = c.post("/api/sessions", json={"world_id": "w1", "participants": []}).json()["id"]
    svc.store.write_text(sid, "transcript.txt", "[00:00:01] GM: Hello")
    svc.store.write_json(sid, "transcript.json", {"participants": {}, "turns": []})
    assert c.post(f"/api/sessions/{sid}/process", json={"steps": ["notes"], "context": {}}).status_code == 200
    for _ in range(50):
        view = c.get(f"/api/sessions/{sid}").json()
        if view["status"] in ("ready", "error"):
            break
        time.sleep(0.1)
    assert view["status"] == "ready", view.get("error")
    assert view["progress"] == {"step": "done", "pct": 1.0, "message": "Done"}
    assert seen == {"status": "generating", "message": "Indexing for the assistant", "title": "The Drowned Bell"}


def test_render_keeps_markers_and_escapes_html():
    notes = SessionNotes.model_validate(NOTES)
    journal = render_journal({"number": 3, "date": "2026-11-01"}, notes, {"turns": [], "participants": {}})
    assert journal["journal_name"] == "S003 · 2026-11-01 · The Drowned Bell"
    recap = journal["pages"][0]["html"]
    assert "[[Bram]]" in recap and "Where we left off" in recap
    assert '<span class="gs-ts">00:01:00</span>' in journal["pages"][1]["html"]
    assert to_html("<img src=x onerror=alert(1)>").startswith("<p>&lt;img")


def test_assistant_extracts_shelf_actions():
    from scribbler.assistant import build_messages, postprocess

    text = ("I'll shelve the Chapter 1 scenes and Bram.\n```scribbler-action\n"
            '{"action": "shelve", "summary": "Chapter 1", "targets": [{"type": "Scene", "folder": "Saltmarsh/Chapter 1"},'
            ' {"type": "Actor", "name": "Bram"}, {"type": "Bogus", "name": "X"}, {"oops": 1}]}\n```\n'
            '```scribbler-action\n{"action": "delete", "targets": [{"name": "Y"}]}\n```')
    out = postprocess(text, [])
    assert out["actions"] == [{"action": "shelve", "summary": "Chapter 1", "targets": [
        {"folder": "Saltmarsh/Chapter 1", "type": "Scene"}, {"name": "Bram", "type": "Actor"}, {"name": "X"}]}]
    assert "scribbler-action" not in out["html"] and "shelve the Chapter 1" in out["html"]
    msgs = build_messages([{"role": "user", "content": "put chapter 1 away"}], "", "", "- Scene | Saltmarsh | Eel")
    assert "<foundry_inventory>" in msgs[-1].content and msgs[-1].content.endswith("GM: put chapter 1 away")
