from fastapi.testclient import TestClient

from scribbler.config import Config
from scribbler.languages import notes_language, notes_language_rule, whisper_options
from scribbler.server import create_app


def test_whisper_options():
    assert whisper_options({"languages": []}) == {"language": None, "multilingual": False, "initial_prompt": None}
    assert whisper_options({"languages": ["el"]})["language"] == "el"
    assert whisper_options({"language": "de"})["language"] == "de"  # older single-language setting
    mixed = whisper_options({"languages": ["el", "en"], "mixed": True})
    assert mixed["language"] is None and mixed["multilingual"] is True
    assert "initiative" in mixed["initial_prompt"] and "Εντάξει" in mixed["initial_prompt"]
    assert whisper_options({"languages": ["el", "en"], "mixed": False})["initial_prompt"] is None
    assert whisper_options({"languages": ["el", "fr"], "mixed": True})["initial_prompt"] is None  # hint is for English mixing


def test_notes_language(tmp_path):
    cfg = Config(tmp_path)
    assert notes_language(cfg) == ""
    cfg.update({"whisper": {"languages": ["el", "en"]}})
    assert notes_language(cfg) == "Greek"
    cfg.update({"notes": {"language": "en"}})
    assert notes_language(cfg) == "English"
    assert "write every field in English" in notes_language_rule("English")
    assert "verbatim" in notes_language_rule("")


def test_languages_endpoint(tmp_path):
    c = TestClient(create_app(Config(tmp_path)))
    langs = {x["code"]: x for x in c.get("/api/languages").json()}
    assert langs["el"]["native"] == "Ελληνικά" and langs["el"]["mixed_hint"] is True
    assert len(langs) > 30
