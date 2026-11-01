import json

import pytest

from scribbler.config import Config
from scribbler.llm.base import parse_json_loose, strict_schema
from scribbler.notes.schema import notes_schema
from scribbler.sessions import Participant, SessionStore


def test_config_masks_and_keeps_secrets(tmp_path):
    cfg = Config(tmp_path)
    cfg.update({"providers": {**cfg.get("providers"), "anthropic": {"type": "anthropic", "api_key": "sk-secret-1234",
                                                                    "model": "claude-opus-5-5"}}})
    view = cfg.public_view()
    assert view["providers"]["anthropic"]["api_key"] == "****1234"
    assert "token" not in view["server"]
    # Sending the masked value back must not overwrite the real key.
    cfg.update({"providers": view["providers"]})
    assert cfg.get("providers", "anthropic", "api_key") == "sk-secret-1234"
    # A token in an update is ignored.
    token = cfg.token
    cfg.update({"server": {"token": "hijack"}})
    assert cfg.token == token
    assert json.loads((tmp_path / "config.json").read_text())["providers"]["anthropic"]["api_key"] == "sk-secret-1234"


def test_removed_provider_stays_removed(tmp_path):
    cfg = Config(tmp_path)
    providers = dict(cfg.get("providers"))
    providers.pop("openai")
    cfg.update({"providers": providers})
    assert "openai" not in cfg.get("providers")


def test_chunks_assemble_in_order_and_stop_at_gap(tmp_path):
    store = SessionStore(tmp_path)
    s = store.create("world1", participants=[Participant(track_id="u1", user_name="Maria")])
    for seq, data in [(2, b"CC"), (0, b"AA"), (1, b"BB"), (4, b"EE")]:  # out of order, seq 3 missing
        store.add_chunk(s.id, "u1", "seg1", seq, data, start_ms=s.started_at + 500)
    meta = store.segments(s.id)[0]
    assert meta.start_ms == s.started_at + 500
    assert store.assemble_segment(s.id, meta).read_bytes() == b"AABBCC"


def test_session_numbers_increment_per_world(tmp_path):
    store = SessionStore(tmp_path)
    assert store.create("w1").number == 1
    assert store.create("w1").number == 2
    assert store.create("w2").number == 1


def test_ids_are_validated(tmp_path):
    store = SessionStore(tmp_path)
    s = store.create("w1")
    with pytest.raises(ValueError):
        store.add_chunk(s.id, "../evil", "seg", 0, b"x", 0)
    with pytest.raises(ValueError):
        store.get("../../etc")


def test_strict_schema_keeps_title_property():
    schema = notes_schema()
    assert "title" in schema["properties"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    entity = schema["properties"]["entities"]["items"]
    assert entity["additionalProperties"] is False and "$ref" not in json.dumps(schema)


def test_strict_schema_on_nested_refs():
    raw = {"$defs": {"A": {"title": "A", "type": "object", "properties": {"title": {"type": "string", "title": "T"}}}},
           "type": "object", "properties": {"a": {"$ref": "#/$defs/A"}}}
    out = strict_schema(raw)
    assert out["properties"]["a"]["properties"] == {"title": {"type": "string"}}


def test_parse_json_loose():
    assert parse_json_loose('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_loose('noise {"b": [1, 2]} trailing') == {"b": [1, 2]}


def test_config_file_holds_only_changes(tmp_path):
    cfg = Config(tmp_path)
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["server"] == {"token": cfg.token}
    assert "whisper" not in stored  # defaults are not frozen into the file
    cfg.update({"whisper": {"language": "el"}})
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["whisper"] == {"language": "el"}
    assert Config(tmp_path).get("whisper", "model") == "large-v3"


def test_session_file_survives_concurrent_reads(tmp_path):
    """Windows refuses to replace a file another thread has open; reads and writes must retry."""
    import threading

    store = SessionStore(tmp_path)
    s = store.create("w1")
    errors, stop = [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                store.get(s.id)
                store.segments(s.id)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    try:
        for i in range(300):
            store.update(s.id, title=f"t{i}")
            store.add_chunk(s.id, "u1", "seg1", i, b"x", 0)
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert not errors, errors[:3]
    assert store.get(s.id).title == "t299"


def test_old_data_folder_moves_to_the_new_name(tmp_path, monkeypatch):
    from scribbler.config import default_data_dir
    monkeypatch.delenv("GS_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = tmp_path / "GeorgesScribbler"
    (old / "models").mkdir(parents=True)
    (old / "config.json").write_text('{"server": {"token": "kept"}}', encoding="utf-8")
    new = default_data_dir()
    assert new == tmp_path / "GeorgiosScribbler"
    assert not old.exists() and (new / "models").is_dir()
    assert Config(new).token == "kept"
    # With both present, nothing moves.
    old.mkdir()
    assert default_data_dir() == new and old.exists()
