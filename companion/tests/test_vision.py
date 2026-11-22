import json

import pytest
from fastapi.testclient import TestClient

from scribbler import assistant as asst
from scribbler.config import Config
from scribbler.llm import LLMResult, Message, Provider
from scribbler.llm.base import without_images
from scribbler.llm.claude_cli import stdin_payload
from scribbler.server import create_app

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def test_the_cli_gets_pictures_as_content_blocks_and_text_as_before():
    plain = [Message("user", "Hello")]
    assert stdin_payload(plain) == "Hello"
    seen = [Message("user", "Earlier"), Message("assistant", "Sure"), Message("user", "What is this?", images=[{"media_type": "image/png", "data": PIXEL}])]
    payload = json.loads(stdin_payload(seen))
    assert payload["type"] == "user"
    content = payload["message"]["content"]
    assert content[0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PIXEL}}
    assert content[1]["type"] == "text" and content[1]["text"].endswith("What is this?") and "GM: Earlier" in content[1]["text"]


def test_backends_that_cannot_see_are_told_a_picture_was_left_out():
    out = without_images([Message("user", "Look", images=[{"media_type": "image/png", "data": PIXEL}])])
    assert out[0].images == [] and "1 picture(s) attached, which this model cannot see" in out[0].content


def test_only_sane_pictures_go_to_the_model():
    good = {"media_type": "image/jpeg", "data": PIXEL}
    assert asst.clean_images([good, {"media_type": "text/html", "data": PIXEL}, {"media_type": "image/png", "data": "<script>"}, "x", good, good, good]) == [good, good, good]
    assert asst.clean_images([{"media_type": "image/png", "data": "A" * (asst.MAX_IMAGE_CHARS + 1)}]) == []


def test_the_assistant_asks_for_a_route_only_when_the_map_can_be_measured():
    assert "map-route" not in asst.build_system("", "W", "dnd5e")
    assert "map-route" in asst.build_system("", "W", "dnd5e", map_available=True)
    out = asst.postprocess('Let me measure it.\n```map-route\n{"from": "Nokron", "to": "Zugkatil"}\n```', [])
    assert out["requests"] == [{"type": "route", "from": "Nokron", "to": "Zugkatil"}]
    assert "map-route" not in out["html"] and "Zugkatil" not in out["html"]
    assert asst.postprocess('```map-route\n{"from": "A", "to": "A"}\n```', [])["requests"] == []


def test_a_route_can_pass_through_towns_and_keep_off_the_sea():
    out = asst.postprocess('```map-route\n{"from": "Narkoc", "to": "Glukkhar", "via": ["Zugkatil", " ", "Vigkane"], '
                           '"land": true}\n```', [])
    assert out["requests"] == [{"type": "route", "from": "Narkoc", "to": "Glukkhar", "via": ["Zugkatil", "Vigkane"],
                                "land": True}]
    # A round trip is a journey when it passes somewhere; "land" must be true itself, not just truthy.
    out = asst.postprocess('```map-route\n{"from": "A", "to": "A", "via": "B", "land": "yes"}\n```', [])
    assert out["requests"] == [{"type": "route", "from": "A", "to": "A", "via": ["B"]}]


def test_here_is_the_town_of_the_open_scene():
    system = asst.build_system("", "W", "dnd5e", map_available=True, map_here="Narkoc\n")
    assert '"Here" means Narkoc, the town of the scene the GM has open.' in system
    assert '"via"' in system
    assert 'if the GM says "here", ask which town' in asst.build_system("", "W", "dnd5e", map_available=True)
    assert "Here" not in asst.build_system("", "W", "dnd5e", map_here="Narkoc")


def test_the_way_drawn_on_the_map_is_this_route():
    system = asst.build_system("", "W", "dnd5e", map_available=True, map_drawn="Narkoc → Borgzah → Zugkatil, 76 mi")
    assert "The way drawn on the map now: Narkoc → Borgzah → Zugkatil, 76 mi." in system
    assert "way drawn on the map now" not in asst.build_system("", "W", "dnd5e", map_available=True)
    assert "way drawn" not in asst.build_system("", "W", "dnd5e", map_drawn="Narkoc → Tigh, 21 mi")


class SeeingProvider(Provider):
    kind = "fake"
    seen: list = []

    def complete(self, system, prompt, *, schema=None, max_tokens=32000):
        return LLMResult(text="ok")

    def stream(self, system, messages, *, max_tokens=8000, on_usage=None):
        SeeingProvider.seen.append((system, messages))
        yield "I see a map."


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    monkeypatch.setattr(app.state.svc.registry, "for_task", lambda task: SeeingProvider("fake", {}, tmp_path))
    c = TestClient(app)
    c.headers["X-Scribbler-Token"] = cfg.token
    return c


def test_the_chat_passes_the_pictures_and_the_map_rule_on(client):
    SeeingProvider.seen.clear()
    res = client.post("/api/assistant/chat", json={
        "world_id": "w", "messages": [{"role": "user", "content": "What do you see?"}], "use_rag": False,
        "images": [{"media_type": "image/png", "data": PIXEL}], "map": True,
    })
    assert res.status_code == 200
    assert "I see a map." in res.text
    system, messages = SeeingProvider.seen[-1]
    assert "map-route" in system
    assert messages[-1].images == [{"media_type": "image/png", "data": PIXEL}]
