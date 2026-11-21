import json

import pytest
from fastapi.testclient import TestClient

from scribbler.config import Config
from scribbler.corrections import Rules, fix_json
from scribbler.server import create_app


def test_names_are_whole_words_in_their_case_or_capitals():
    r = Rules.parse([{"from": "Alys", "to": "Alice"}], [])
    assert r.apply("Alys met ALYS at Alys's door; the alyssum by Alyssa's house.") == (
        "Alice met ALICE at Alice's door; the alyssum by Alyssa's house.", 3)
    assert r.apply("[00:01:02] Maria: Alys, wait!") == ("[00:01:02] Maria: Alice, wait!", 1)
    # A capitalised name is not a lower-case word: "Will" leaves "will" alone.
    assert Rules.parse([{"from": "Will", "to": "Wil"}], []).apply("Will will come.") == ("Wil will come.", 1)
    assert Rules.parse([{"from": "Gerhardt", "to": "Gérard"}], []).apply("Gerhardt and Gérard") == ("Gérard and Gérard", 1)


def test_details_replace_the_exact_phrase():
    r = Rules.parse([], [{"before": "Drogo, a fisherman", "after": "Drogo, the cook"}])
    assert r.apply("We met Drogo, a fisherman. Drogo, a fisherman, waved.") == ("We met Drogo, the cook. Drogo, the cook, waved.", 2)
    assert r.apply("drogo, a fisherman") == ("drogo, a fisherman", 0)


def test_a_correction_needs_a_rule():
    with pytest.raises(ValueError):
        Rules.parse([{"from": "Alys", "to": "Alys"}, {"from": "", "to": "x"}], [{"before": "", "after": "x"}])


def test_ids_paths_and_hashes_are_never_touched():
    r = Rules.parse([{"from": "Alys", "to": "Alice"}], [])
    data = {"id": "Alys", "track_id": "Alys", "journal_uuid": "JournalEntry.Alys", "speaker": "Alys", "turns": [{"text": "Alys runs", "segment_id": "Alys"}]}
    new, n = fix_json(data, r)
    assert n == 2
    assert new == {"id": "Alys", "track_id": "Alys", "journal_uuid": "JournalEntry.Alys", "speaker": "Alice", "turns": [{"text": "Alice runs", "segment_id": "Alys"}]}


@pytest.fixture()
def client(tmp_path):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    svc = app.state.svc
    reindexed = []
    svc.extra["corrections"].reindex = reindexed.append
    c = TestClient(app)
    c.headers["X-Scribbler-Token"] = cfg.token
    return c, svc, reindexed


def session_with_text(svc, world: str, title: str, said: str):
    s = svc.store.create(world, title=title, number=1)
    svc.store.update(s.id, glossary=["Alys", "Drogo"])
    svc.store.write_json(s.id, "transcript.json", {"participants": {"t1": {"name": "Maria"}}, "turns": [{"track_id": "t1", "start": 1.0, "text": said}]})
    svc.store.write_json(s.id, "notes.json", {"recap": f"The party met Alys. {said}", "entities": [{"name": "Alys", "existing_id": "JournalEntry.abc"}]})
    svc.store.write_text(s.id, "transcript.md", f"[00:00:01] Maria: {said}\n")
    return s


def test_preview_apply_and_undo_over_a_worlds_sessions(client):
    c, svc, reindexed = client
    a = session_with_text(svc, "w1", "Session 1", "Alys fishes all night.")
    b = session_with_text(svc, "w1", "Session 2", "Nobody here.")
    other = session_with_text(svc, "w2", "Elsewhere", "Alys in another world.")
    body = {"world_id": "w1", "names": [{"from": "Alys", "to": "Alice"}], "details": []}
    prev = c.post("/api/corrections/preview", json=body).json()["sessions"]
    # Both w1 sessions have Alys in their glossary and notes; only the first says her name in the transcript.
    by_id = {p["session_id"]: p for p in prev}
    assert set(by_id) == {a.id, b.id}
    assert {f["file"] for f in by_id[a.id]["files"]} == {"session.json", "transcript.json", "transcript.md", "notes.json"}
    assert by_id[a.id]["files"][1]["samples"][0]["after"].endswith("Alice fishes all night.")
    # Nothing was written by the preview.
    assert "Alys fishes" in svc.store.read_json(a.id, "transcript.json")["turns"][0]["text"]

    # The GM leaves only the first session ticked.
    done = c.post("/api/corrections/apply", json={**body, "sessions": [a.id]}).json()
    assert done["sessions"] == {a.id: ["session.json", "transcript.json", "transcript.md", "notes.json"]}
    assert svc.store.read_json(a.id, "transcript.json")["turns"][0]["text"] == "Alice fishes all night."
    assert svc.store.get(a.id).glossary == ["Alice", "Drogo"]
    assert svc.store.read_json(a.id, "notes.json")["entities"][0] == {"name": "Alice", "existing_id": "JournalEntry.abc"}
    assert svc.store.get(b.id).glossary == ["Alys", "Drogo"]
    assert svc.store.read_json(other.id, "transcript.json")["turns"][0]["text"] == "Alys in another world."
    assert reindexed == [a.id]

    # The module keeps its own undo data beside it.
    assert c.put(f"/api/corrections/{done['id']}/foundry", json={"foundry": [{"uuid": "Actor.x", "field": "name", "old": "Alys"}]}).json() == {"ok": True}
    assert c.get(f"/api/corrections/{done['id']}/foundry").json()["foundry"][0]["old"] == "Alys"

    undone = c.post(f"/api/corrections/{done['id']}/undo").json()
    assert undone["undone"]
    assert svc.store.read_json(a.id, "transcript.json")["turns"][0]["text"] == "Alys fishes all night."
    assert svc.store.get(a.id).glossary == ["Alys", "Drogo"]
    assert reindexed == [a.id, a.id]
    assert c.post("/api/corrections/nothing/undo").status_code == 400


def test_the_assistant_proposes_a_correction():
    from scribbler.assistant import RULES, postprocess
    assert '"action": "correct"' in RULES
    text = 'I will fix both.\n```scribbler-action\n{"action": "correct", "summary": "Alys is Alice", "names": [{"from": "Alys", "to": "Alice"}, {"from": "Alice", "to": "Alice"}], "details": [{"before": "a fisherman", "after": "the cook"}, "junk"]}\n```'
    out = postprocess(text, [])
    assert out["actions"] == [{"action": "correct", "summary": "Alys is Alice", "names": [{"from": "Alys", "to": "Alice"}], "details": [{"before": "a fisherman", "after": "the cook"}]}]
    assert "scribbler-action" not in out["html"]
    assert postprocess('```scribbler-action\n{"action": "correct", "names": []}\n```', [])["actions"] == []


def test_the_notes_writer_knows_how_an_entity_was_misheard():
    from scribbler.notes.prompts import context_blocks
    blocks = context_blocks({"entities": [{"id": "J.1", "type": "npc", "name": "Alice", "aliases": ["the fisher"], "heard": ["Alys"]}]}, {"number": 1})
    assert "Alice | aliases: the fisher | misheard as: Alys" in "\n".join(blocks)
