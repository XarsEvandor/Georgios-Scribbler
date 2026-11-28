"""The assistant reads sheets and journals in Foundry and proposes edits to sheets."""
import pytest
from fastapi.testclient import TestClient

from scribbler import assistant as asst
from scribbler.config import Config
from scribbler.llm import LLMResult, Provider
from scribbler.server import create_app


def test_the_sheet_rules_come_only_when_the_module_can_read_and_change_sheets():
    assert "foundry-read" not in asst.build_system("", "W", "dnd5e")
    system = asst.build_system("", "W", "dnd5e", sheets=True)
    assert "foundry-read" in system and '"action": "edit"' in system and "unlinked token" in system.lower()


def test_an_edit_keeps_only_paths_and_values_foundry_can_take():
    text = ('Grukk gets stronger: STR 18 to 22.\n```scribbler-action\n{"action": "edit", "summary": "Grukk: STR 22", '
            '"target": "Scene.a1.Token.b2", "changes": [{"path": "system.abilities.str.value", "value": 22}, '
            '{"path": "flags.core.sheetClass", "value": "x"}, {"path": "system.traits.dr.value", "value": ["fire", "cold"]}, '
            '{"path": "system.attributes", "value": {"hp": 1}}, {"path": "name", "value": "Grukk the Strong"}], '
            '"add_items": [{"name": "Greataxe", "compendium": true}, {"name": "Berserk", "type": "feat", "description": "+2 damage."}, {"type": "feat"}], '
            '"remove_items": ["Strike", " "], "item_changes": [{"item": "Peat Spade", "path": "system.description.value", "value": "<p>Big.</p>"}, '
            '{"path": "name", "value": "no item"}]}\n```')
    out = asst.postprocess(text, [])
    assert out["html"].strip() == "<p>Grukk gets stronger: STR 18 to 22.</p>"
    [edit] = out["actions"]
    assert edit["target"] == "Scene.a1.Token.b2"
    assert edit["changes"] == [{"path": "system.abilities.str.value", "value": 22},
                               {"path": "system.traits.dr.value", "value": ["fire", "cold"]},
                               {"path": "name", "value": "Grukk the Strong"}]
    assert edit["add_items"] == [{"name": "Greataxe", "compendium": True}, {"name": "Berserk", "type": "feat", "description": "+2 damage."}]
    assert edit["remove_items"] == ["Strike"]
    assert edit["item_changes"] == [{"item": "Peat Spade", "path": "system.description.value", "value": "<p>Big.</p>"}]


def test_an_edit_without_a_target_or_without_changes_is_dropped():
    no_target = '```scribbler-action\n{"action": "edit", "changes": [{"path": "system.abilities.str.value", "value": 22}]}\n```'
    nothing = '```scribbler-action\n{"action": "edit", "target": "Actor.x", "changes": [{"path": "img", "value": "a.png"}]}\n```'
    assert asst.postprocess(no_target, [])["actions"] == []
    assert asst.postprocess(nothing, [])["actions"] == []


def test_the_assistant_asks_foundry_for_whole_documents():
    out = asst.postprocess('```foundry-read\n{"documents": [{"name": "Vinnet Thistlebeard"}, {"uuid": "JournalEntry.abc"}, '
                           '"Galauche", {"name": " "}, {"name": "5"}, {"name": "6"}]}\n```', [])
    assert out["html"].strip() == ""
    assert out["requests"] == [{"type": "read", "documents": [{"name": "Vinnet Thistlebeard"}, {"uuid": "JournalEntry.abc"},
                                                              {"name": "Galauche"}, {"name": "5"}]}]


class SeeingProvider(Provider):
    kind = "fake"
    seen: list = []

    def complete(self, system, prompt, *, schema=None, max_tokens=32000):
        return LLMResult(text="ok")

    def stream(self, system, messages, *, max_tokens=8000, on_usage=None):
        SeeingProvider.seen.append((system, messages))
        yield "Done."


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    monkeypatch.setattr(app.state.svc.registry, "for_task", lambda task: SeeingProvider("fake", {}, tmp_path))
    c = TestClient(app)
    c.headers["X-Scribbler-Token"] = cfg.token
    return c


def test_the_chat_sends_what_is_open_in_foundry_only_with_the_sheet_rules(client):
    ask = {"world_id": "w", "messages": [{"role": "user", "content": "Give the bull fighter more strength"}], "use_rag": False,
           "foundry_view": "Scene: Temple\n- Grukk Hornsby [Scene.a1.Token.b2]"}
    assert client.post("/api/assistant/chat", json={**ask, "sheets": True}).status_code == 200
    system, messages = SeeingProvider.seen[-1]
    assert "foundry-read" in system
    assert "<foundry_view>\nScene: Temple\n- Grukk Hornsby [Scene.a1.Token.b2]\n</foundry_view>" in messages[-1].content
    assert messages[-1].content.endswith("GM: Give the bull fighter more strength")
    assert client.post("/api/assistant/chat", json=ask).status_code == 200
    system, messages = SeeingProvider.seen[-1]
    assert "foundry-read" not in system and "foundry_view" not in messages[-1].content
