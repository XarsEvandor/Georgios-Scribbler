"""Setup endpoints: the companion's own page, one-click pairing, and the Foundry wizard's view."""
import pytest
from fastapi.testclient import TestClient

from scribbler.config import Config
from scribbler.server import create_app

LOCAL = "http://127.0.0.1:8765"
FOUNDRY = "https://foundry.example.com"


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    app = create_app(cfg)
    claude = app.state.svc.extra["claude"]
    monkeypatch.setattr(claude, "get", lambda fresh=False: {"installed": True, "logged_in": True, "plan": "max"})
    return cfg, TestClient(app, base_url=LOCAL)


def test_page_and_local_overview(setup):
    cfg, c = setup
    assert "Georgios Scribbler" in c.get("/").text
    assert c.get("/pair/abc").status_code == 200
    assert c.get("/static/app.js").headers["cache-control"] == "no-cache"  # an update shows at once
    view = c.get("/local/overview").json()
    assert view["token"] == cfg.token
    assert view["claude"]["logged_in"] is True
    assert {ch["id"] for ch in view["whisper"]["choices"]} == {"large-v3", "turbo", "small"}
    assert view["manifest_url"].endswith("/releases/latest/download/module.json")


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"},
    {"Origin": "http://localhost:30000"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Host": "evil.example:8765"},  # DNS rebinding: a foreign name pointed at 127.0.0.1
])
def test_local_endpoints_refuse_other_sites(setup, headers):
    _cfg, c = setup
    assert c.get("/local/overview", headers=headers).status_code == 403
    assert c.post("/local/token/reset", headers=headers).status_code == 403


def test_wizard_overview_needs_the_token_and_never_shows_it(setup):
    cfg, c = setup
    assert c.get("/api/setup/overview").status_code == 401
    view = c.get("/api/setup/overview", headers={"X-Scribbler-Token": cfg.token}).json()
    assert "token" not in view and "pending" not in view


def test_one_click_pairing(setup):
    cfg, c = setup
    rid = c.post("/api/pair/request", json={"world": "Wallachia", "user": "Gamemaster"},
                 headers={"Origin": FOUNDRY}).json()["id"]
    assert c.get(f"/api/pair/request/{rid}").json() == {"state": "pending"}
    pending = c.get("/local/overview").json()["pending"]
    assert pending[0]["origin"] == FOUNDRY and pending[0]["world"] == "Wallachia"
    # The requesting site can't approve itself.
    assert c.post(f"/local/pair/{rid}/approve", headers={"Origin": FOUNDRY}).status_code == 403
    assert c.post(f"/local/pair/{rid}/approve", headers={"Origin": LOCAL}).status_code == 200
    assert c.get(f"/api/pair/request/{rid}").json() == {"state": "approved", "token": cfg.token}
    # The token leaves once.
    assert c.get(f"/api/pair/request/{rid}").json() == {"state": "expired"}
    assert c.get("/local/overview").json()["connections"][0]["world"] == "Wallachia"


def test_denied_pairing_gets_no_token(setup):
    _cfg, c = setup
    rid = c.post("/api/pair/request", json={"world": "W"}, headers={"Origin": FOUNDRY}).json()["id"]
    c.post(f"/local/pair/{rid}/deny")
    assert c.get(f"/api/pair/request/{rid}").json() == {"state": "denied"}


def test_reset_disconnects_every_browser(setup):
    cfg, c = setup
    old = cfg.token
    assert c.get("/api/status", headers={"X-Scribbler-Token": old}).status_code == 200
    c.post("/local/token/reset")
    assert cfg.token != old
    assert c.get("/api/status", headers={"X-Scribbler-Token": old}).status_code == 401
    assert Config(cfg.data_dir).token == cfg.token  # persisted


def test_model_fits_the_hardware(tmp_path, monkeypatch):
    from scribbler import onboarding
    assert onboarding.recommended_model({"usable": True, "vram_gb": 12.0}) == "large-v3"
    assert onboarding.recommended_model({"usable": True, "vram_gb": 4.0}) == "turbo"
    assert onboarding.recommended_model({"usable": False, "name": None}) == "turbo"
    cfg = Config(tmp_path)
    monkeypatch.setattr(onboarding, "detect_gpu", lambda: {"usable": False})
    assert onboarding.resolve_device(cfg) == ("cpu", "int8")
    monkeypatch.setattr(onboarding, "detect_gpu", lambda: {"usable": True})
    assert onboarding.resolve_device(cfg) == ("cuda", "float16")


def test_model_choice_is_validated(setup):
    cfg, c = setup
    assert c.post("/local/whisper", json={"model": "gpt-5"}).status_code == 400
    assert c.post("/local/whisper", json={"model": "turbo"}).json()["model"] == "turbo"
    assert cfg.get("whisper", "model") == "turbo"
