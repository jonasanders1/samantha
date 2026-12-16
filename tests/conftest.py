import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import os  # noqa: E402
import tempfile  # noqa: E402

import pytest  # noqa: E402

# Tests never write to the real logs (transcript.log, requests.csv, tasks.csv...).
os.environ["ORBIT_LOG_DIR"] = tempfile.mkdtemp(prefix="orbit-test-logs-")

# ...and never read the owner's own data: a made-up owner (tests/fixtures/profile.yaml) and the repo's templates.
import shutil  # noqa: E402

_HOME = Path(tempfile.mkdtemp(prefix="orbit-test-home-"))
os.environ["ORBIT_HOME"] = str(_HOME)
_REPO = Path(__file__).resolve().parent.parent
# The templates (home.example/) except their sample contexts: the fixture profile lists its own work areas.
shutil.copytree(_REPO / "home.example", _HOME, ignore=shutil.ignore_patterns("contexts"), dirs_exist_ok=True)
shutil.copy(_REPO / "tests" / "fixtures" / "profile.yaml", _HOME / "me" / "profile.yaml")
(_HOME / "layout.yaml").write_text("layout: 2\n")


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Tests never start Claude Code: the bridge is stubbed and ask_claude starts unconnected."""
    import orbit.main as m
    from orbit.tools import claude

    monkeypatch.setattr(claude, "HANDLER", None)
    monkeypatch.setattr(m, "setup_claude", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def no_real_spotify(monkeypatch):
    """Tests never touch the Keychain or the Spotify Web API unless they swap in a fake client."""
    from orbit import spotify

    def not_connected():
        raise spotify.NotConnected(spotify.NOT_CONNECTED)

    monkeypatch.setattr(spotify, "client", not_connected)


@pytest.fixture(autouse=True)
def no_real_claude_code(monkeypatch):
    """v2: tests must pass a fake client; starting the real Claude Code CLI fails the test."""
    import claude_agent_sdk

    class Refuse:
        def __init__(self, *a, **k):
            raise AssertionError("a test tried to start the real Claude Code (pass a fake client)")

    monkeypatch.setattr(claude_agent_sdk, "ClaudeSDKClient", Refuse)


@pytest.fixture(autouse=True)
def no_background_learning(monkeypatch):
    """Learning after a turn would ask the real Haiku: off in tests (test_learn passes a fake model)."""
    from orbit import hidden, learn

    monkeypatch.setattr(learn, "ENABLED", [False])
    monkeypatch.setattr(hidden, "ENABLED", [True])
    hidden.clear()


@pytest.fixture(autouse=True)
def no_real_learning(monkeypatch):
    """Learning from mistakes never calls a model or commits the test home; tests pass their own ask=."""
    from orbit import lessons

    def refuse(*a, **k):
        raise RuntimeError("no model in tests")

    monkeypatch.setattr(lessons, "_ask", refuse)
    monkeypatch.setattr(lessons, "COMMIT", [False])


@pytest.fixture(autouse=True)
def fresh_permissions(monkeypatch, tmp_path):
    """Each test starts with no standing permissions (a yes in one test must not carry into the next)."""
    from orbit import grants, profile

    real = profile.path
    monkeypatch.setattr(profile, "path", lambda k: tmp_path / "permissions.yaml" if k == "permissions" else real(k))
    monkeypatch.setattr(grants, "COMMIT", [False])


@pytest.fixture(autouse=True)
def no_real_translation(monkeypatch):
    """Read-backs of Norwegian drafts never call a model in tests."""
    from orbit import language

    monkeypatch.setattr(language, "to_english", lambda text: None)
    monkeypatch.setattr(language, "gist", lambda text: None)


# On the Linux dev VM (where Orbit's coding agents run) the Mac-only packages aren't installed. A test that needs
# one is skipped there instead of failing, so the rest of the suite still says whether a change is good.
MAC_ONLY = ("objc", "AppKit", "Foundation", "Quartz", "ApplicationServices", "Vision", "AVFoundation", "CoreMedia",
            "Contacts", "pynput", "rumps", "mlx", "parakeet_mlx", "mlx_audio", "sounddevice")


def _mac_only_missing(exc) -> bool:
    return (sys.platform != "darwin" and isinstance(exc, ImportError)
            and (getattr(exc, "name", None) or "").split(".")[0] in MAC_ONLY)


# Test files that import a Mac-only module at the top (the panel's AppKit views).
collect_ignore = [] if sys.platform == "darwin" else ["test_cards.py", "test_markdown_view.py"]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if call.excinfo is not None and rep.failed and _mac_only_missing(call.excinfo.value):
        rep.outcome = "skipped"
        rep.longrepr = (str(item.path), item.location[1] or 0, f"needs the Mac ({call.excinfo.value.name})")


# Tests that need the Mac itself (PortAudio, the Accessibility API, the wake-word model) but catch the error inside.
MAC_ONLY_TESTS = {
    "test_llm.py::test_multi_action_runs_both_tools",
    "test_llm.py::test_identical_call_is_not_run_twice",
    "test_uiax.py::test_ui_do_stops_before_send_and_never_presses_it",
    "test_v2.py::test_record_ptt_discards_cancelled_and_keeps_held",
    "test_v2.py::test_toggle_records_through_silence_until_second_tap",
    "test_voice_wake.py::test_the_shipped_model_is_quiet_on_silence_and_noise",
}


def pytest_collection_modifyitems(config, items):
    if sys.platform == "darwin":
        return
    for item in items:
        if f"{item.path.name}::{item.name}" in MAC_ONLY_TESTS:
            item.add_marker(pytest.mark.skip(reason="needs the Mac"))


@pytest.fixture(autouse=True)
def no_real_paradev(monkeypatch):
    """Tests never run the paradev CLI to watch an agent: they pass a fake probe (tests/test_handoffs.py)."""
    from orbit import handoffs

    async def refuse(self, *a, **k):
        raise AssertionError("a test tried to run the real paradev CLI (pass a fake probe)")

    monkeypatch.setattr(handoffs.CliProbe, "_cli", refuse)
    yield
    handoffs.CURRENT[0] = None
