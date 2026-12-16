"""The location tool: registration, and what it says for each answer of Orbit.app's --locate helper (faked)."""
import json
import subprocess
import sys

import pytest

from orbit import claude_bridge, live, permissions
from orbit.agent_core import ORBIT_AUTO
from orbit.tools import TOOLS, ToolCall, dispatch, location, macos


@pytest.fixture
def fake_app(monkeypatch, tmp_path):
    """A built Orbit.app whose executable answers with `answer` (a dict, or raw stdout text)."""
    exe = tmp_path / "Orbit.app/Contents/MacOS/Orbit"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    (tmp_path / "Orbit.app/Contents/Info.plist").write_text("<key>NSLocationWhenInUseUsageDescription</key>")
    monkeypatch.setattr(location, "APP_EXE", exe)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(macos, "DRY_RUN", False)
    calls = []
    state = {"answer": {"status": "ok"}}

    def run(cmd, **kw):
        calls.append(cmd)
        a = state["answer"]
        if isinstance(a, Exception):
            raise a
        out = a if isinstance(a, str) else json.dumps(a)
        return subprocess.CompletedProcess(cmd, 0, stdout=out + "\n", stderr="")

    monkeypatch.setattr(location.subprocess, "run", run)
    state["calls"] = calls
    return state


def say(answer, fake_app):
    fake_app["answer"] = answer
    return dispatch(ToolCall("location", {}))


def test_registered_for_the_guard_and_claude():
    t = TOOLS["location"]
    assert t.parameters == {} and "where am I" in t.description and "Example" in t.description
    assert "location" in ORBIT_AUTO
    assert claude_bridge.is_read_only("mcp__orbit__location")
    assert "mcp__orbit__location" in claude_bridge.VOICE_PROMPT
    assert live.friendly("mcp__orbit__location") == "Finding where your Mac is…"


def test_granted_says_the_place_and_details(fake_app):
    out = say({"status": "ok", "lat": 12.34567, "lon": 76.54321, "accuracy_m": 35, "street": "Main Street",
               "area": "Old Town", "city": "Springfield", "region": "Springfield", "country": "Freedonia"}, fake_app)
    assert out.ok
    assert out.result == ("Your Mac is in Main Street, Old Town, Springfield, Freedonia. "
                          "Accurate to about 35 metres; coordinates 12.34567, 76.54321.")
    assert fake_app["calls"][0][1:] == ["--locate"]
    assert fake_app["calls"][0][0].endswith("Orbit.app/Contents/MacOS/Orbit")


def test_granted_without_place_name(fake_app):
    out = say({"status": "ok", "lat": 1.5, "lon": 2.25, "accuracy_m": 1200}, fake_app)
    assert out.result.startswith("I have your Mac's position, but not a place name")
    assert "1200 metres" in out.result and "1.50000, 2.25000" in out.result


@pytest.mark.parametrize("status", ["denied", "restricted"])
def test_denied_points_to_location_services(fake_app, status):
    out = say({"status": status}, fake_app)
    assert "Privacy & Security > Location Services" in out.result and "Turn on Orbit" in out.result
    assert "Location Services itself must be on" in out.result
    assert "IP" not in out.result


def test_off_and_asked_and_timeout(fake_app):
    assert "Location Services is off" in say({"status": "off"}, fake_app).result
    assert "Click Allow, then ask me again" in say({"status": "asked"}, fake_app).result
    assert "didn't find a position within 10 seconds" in say({"status": "timeout"}, fake_app).result


def test_helper_hangs(fake_app):
    out = say(subprocess.TimeoutExpired("Orbit", 45), fake_app)
    assert not out.ok and "didn't answer in time" in out.result


def test_old_app_is_never_started(fake_app):
    """An Orbit.app built before this tool would ignore --locate and start a second Orbit."""
    location.APP_EXE.parent.parent.joinpath("Info.plist").write_text("<key>NSMicrophoneUsageDescription</key>")
    out = say({"status": "ok"}, fake_app)
    assert not out.ok and "Rebuild it with scripts/build_app.sh" in out.result
    assert fake_app["calls"] == []


def test_not_built(monkeypatch, tmp_path):
    monkeypatch.setattr(location, "APP_EXE", tmp_path / "missing")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(macos, "DRY_RUN", False)
    out = dispatch(ToolCall("location", {}))
    assert not out.ok and "scripts/build_app.sh" in out.result


def test_status_for_the_permissions_report(fake_app):
    for answer, want in [("allowed", True), ("not_determined", "not asked yet"), ("denied", False), ("off", False)]:
        fake_app["answer"] = {"status": answer}
        assert location.status() == want
    assert fake_app["calls"][-1][1:] == ["--location-status"]
    fake_app["answer"] = "garbage"
    assert location.status().startswith("unknown")


def test_permissions_report_includes_location(monkeypatch):
    monkeypatch.setattr(location, "status", lambda: "not asked yet")
    assert permissions.status()["location"] == "not asked yet"
