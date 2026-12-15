"""The permission setup asks only for what's missing and opens its System Settings page."""
from samantha import permissions as P


def test_setup_asks_only_for_missing_permissions(monkeypatch):
    state = {"accessibility": True, "input_monitoring": False, "microphone": True, "screen": False}
    asked, opened = [], []

    def request(key):
        asked.append(key)
        state[key] = True  # the user switches it on

    monkeypatch.setattr(P, "status", lambda: dict(state))
    monkeypatch.setattr(P, "_request", request)
    monkeypatch.setattr(P, "open_pane", opened.append)
    monkeypatch.setattr(P.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    final = P.run_setup(wait_s=0.1, poll_s=0.01)
    assert asked == ["input_monitoring", "screen"]
    assert opened == ["Privacy_ListenEvent", "Privacy_ScreenCapture"]
    assert all(v is True for v in final.values())
