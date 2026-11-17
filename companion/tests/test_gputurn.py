"""GPU turns through Georgios' launcher: wait while art holds the GPU, carry on without a launcher."""
from scribbler import gputurn


def test_no_launcher_means_no_waiting(monkeypatch):
    def refused(path, body, timeout=2.0):
        raise ConnectionRefusedError()
    monkeypatch.setattr(gputurn, "_post", refused)
    ran = []
    with gputurn.gpu_turn("scribbler"):
        ran.append(True)
    assert ran == [True]


def test_waits_for_art_then_releases(monkeypatch):
    calls = []
    replies = iter([{"granted": False, "holder": {"owner": "art"}}, {"granted": False, "holder": {"owner": "art"}},
                    {"granted": True}])

    def fake(path, body, timeout=2.0):
        calls.append(path)
        return next(replies) if path == "/gpu/acquire" else {"released": True}
    monkeypatch.setattr(gputurn, "_post", fake)
    monkeypatch.setattr(gputurn.time, "sleep", lambda s: None)
    with gputurn.gpu_turn("scribbler"):
        calls.append("work")
    assert calls == ["/gpu/acquire", "/gpu/acquire", "/gpu/acquire", "work", "/gpu/release"]


def test_releases_even_when_the_work_fails(monkeypatch):
    calls = []

    def fake(path, body, timeout=2.0):
        calls.append(path)
        return {"granted": True} if path == "/gpu/acquire" else {"released": True}
    monkeypatch.setattr(gputurn, "_post", fake)
    try:
        with gputurn.gpu_turn("scribbler"):
            raise RuntimeError("whisper broke")
    except RuntimeError:
        pass
    assert calls == ["/gpu/acquire", "/gpu/release"]
