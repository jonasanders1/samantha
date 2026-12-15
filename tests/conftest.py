import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import os  # noqa: E402
import tempfile  # noqa: E402

import pytest  # noqa: E402

# Tests never write to the real logs (transcript.log, requests.csv, tasks.csv...).
os.environ["SAMANTHA_LOG_DIR"] = tempfile.mkdtemp(prefix="samantha-test-logs-")

# ...and never read the owner's own data: a made-up owner (tests/fixtures/profile.yaml) and the repo's templates.
import shutil  # noqa: E402

_HOME = Path(tempfile.mkdtemp(prefix="samantha-test-home-"))
os.environ["SAMANTHA_HOME"] = str(_HOME)
_REPO = Path(__file__).resolve().parent.parent
# The templates (home.example/) except their sample contexts: the fixture profile lists its own work areas.
shutil.copytree(_REPO / "home.example", _HOME, ignore=shutil.ignore_patterns("contexts"), dirs_exist_ok=True)
shutil.copy(_REPO / "tests" / "fixtures" / "profile.yaml", _HOME / "me" / "profile.yaml")
(_HOME / "layout.yaml").write_text("layout: 2\n")


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Tests never start Claude Code: the bridge is stubbed and ask_claude starts unconnected."""
    import samantha.main as m
    from samantha.tools import claude

    monkeypatch.setattr(claude, "HANDLER", None)
    monkeypatch.setattr(m, "setup_claude", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def no_real_spotify(monkeypatch):
    """Tests never touch the Keychain or the Spotify Web API unless they swap in a fake client."""
    from samantha import spotify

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
    from samantha import hidden, learn

    monkeypatch.setattr(learn, "ENABLED", [False])
    monkeypatch.setattr(hidden, "ENABLED", [True])
    hidden.clear()


@pytest.fixture(autouse=True)
def no_real_learning(monkeypatch):
    """Learning from mistakes never calls a model or commits the test home; tests pass their own ask=."""
    from samantha import lessons

    def refuse(*a, **k):
        raise RuntimeError("no model in tests")

    monkeypatch.setattr(lessons, "_ask", refuse)
    monkeypatch.setattr(lessons, "COMMIT", [False])


@pytest.fixture(autouse=True)
def fresh_permissions(monkeypatch, tmp_path):
    """Each test starts with no standing permissions (a yes in one test must not carry into the next)."""
    from samantha import grants, profile

    real = profile.path
    monkeypatch.setattr(profile, "path", lambda k: tmp_path / "permissions.yaml" if k == "permissions" else real(k))
    monkeypatch.setattr(grants, "COMMIT", [False])


@pytest.fixture(autouse=True)
def no_real_translation(monkeypatch):
    """Read-backs of Norwegian drafts never call a model in tests."""
    from samantha import language

    monkeypatch.setattr(language, "to_english", lambda text: None)
