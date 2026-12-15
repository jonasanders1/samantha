import numpy as np
import pytest

from samantha import config
from samantha.eval import check
from samantha.main import DISMISS, QUIT, is_yes, main
from samantha.stt import FRAME, Endpointer, SileroVAD
from samantha.tools import ToolCall


def frames(n):
    return [np.zeros(FRAME, dtype=np.float32) for _ in range(n)]


def test_endpointer_cuts_after_silence():
    ep = Endpointer(threshold=0.5, silence_ms=320, max_seconds=15, no_speech_timeout_s=5, pre_roll_ms=96)
    states = []
    for f, p in zip(frames(30), [0.1] * 5 + [0.9] * 10 + [0.1] * 15):
        states.append(ep.push(f, p))
        if states[-1] == "done":
            break
    assert states[:5] == ["waiting"] * 5
    assert states[5] == "speech"
    assert "done" in states
    done_at = states.index("done")
    assert done_at == 5 + 10 + 10 - 1  # 10 silent frames of 32 ms = 320 ms
    assert len(ep.audio()) == FRAME * (3 + 10 + 10)  # pre-roll + speech + trailing silence


def test_endpointer_times_out_without_speech():
    ep = Endpointer(no_speech_timeout_s=0.32)
    states = [ep.push(f, 0.0) for f in frames(10)]
    assert states[-1] == "timeout" and not ep.started


def test_endpointer_max_length():
    ep = Endpointer(max_seconds=0.64)
    states = [ep.push(f, 0.99) for f in frames(25)]
    assert states.index("done") == 19


def test_silero_vad_runs_without_torch():
    import sys

    vad = SileroVAD()
    silence = float(np.mean([vad(f) for f in frames(10)]))
    rng = np.random.default_rng(0)
    noise = float(np.mean([vad((rng.standard_normal(FRAME) * 0.01).astype(np.float32)) for _ in range(10)]))
    assert 0 <= silence < 0.2 and 0 <= noise < 0.5
    assert "torch" not in sys.modules
    with pytest.raises(ValueError):
        vad(np.zeros(100, dtype=np.float32))


@pytest.mark.parametrize("answer,yes", [("Yes.", True), ("yeah go ahead", True), ("No.", False),
                                        ("no, don't", False), ("", False), ("Okay.", True), ("Cancel.", False)])
def test_is_yes(answer, yes):
    assert is_yes(answer) is yes


def test_dismiss_and_quit_phrases():
    assert DISMISS.match("Never mind.") and not DISMISS.match("never mind the volume, open safari")
    assert QUIT.match("Goodbye Samantha.") and not QUIT.match("quit spotify")


def test_eval_check():
    exp = {"tool": "set_volume", "args": {"level": 30}}
    assert check(exp, [ToolCall("set_volume", {"level": "30"})])[0]
    assert not check(exp, [ToolCall("set_volume", {"level": 31})])[0]
    assert not check(exp, [ToolCall("open_app", {"name": "x"})])[0]
    assert check({"tool": "none"}, [])[0]
    assert check({"tool": "open_app", "args": {"name": ["code", "visual"]}}, [ToolCall("open_app", {"name": "VS Code"})])[0]


def test_eval_file_is_valid():
    import yaml

    from samantha.tools import TOOLS

    cases = yaml.safe_load((config.ROOT / "evals" / "commands.yaml").read_text())
    assert len(cases) >= 30
    for c in cases:
        one = c["expect"].get("tool")
        wanted = c["expect"].get("tools") or (one if isinstance(one, list) else [one])
        assert all(t in TOOLS or t == "none" for t in wanted)
    tested = set()
    for c in cases:
        one = c["expect"].get("tool", [])
        tested |= set(one if isinstance(one, list) else [one]) | set(c["expect"].get("tools", []))
    assert tested >= set(TOOLS)  # every tool is tested


def test_config_merge(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("llm:\n  model: other:1b\n")
    cfg = config.load(p)
    assert cfg["llm"]["model"] == "other:1b" and cfg["llm"]["temperature"] == 0.6
    cfg = config.load()
    assert cfg["llm"]["model"] == "nemotron-3-nano:4b"


def test_list_tools(capsys):
    main(["--list-tools"])
    out = capsys.readouterr().out
    assert "open_app" in out and "quit_app" in out and "[asks first]" in out


def test_text_mode_end_to_end(monkeypatch, capsys, tmp_path):
    """Typed command -> fake model -> real tool (dry run) -> printed reply and latency log."""
    import samantha.main as m
    from samantha.llm import Brain

    from test_llm import FakeClient, chunk

    client = FakeClient([], [], [chunk(tool_calls=[("open_url", {"url": "youtube.com"})])])  # first two: warm-up
    monkeypatch.setattr(m, "build_brain", lambda cfg: Brain(cfg["llm"], client))
    inputs = iter(["open youtube", "quit"])
    monkeypatch.setattr("builtins.input", lambda *a: next(inputs))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    main(["--text", "--dry-run", "--brain", "local"])
    out = capsys.readouterr().out
    assert "Samantha: Opened youtube.com." in out
    assert "open_url({'url': 'youtube.com'})" in out
    log = (tmp_path / "logs" / "latency.csv").read_text().splitlines()
    assert log[0].startswith("time,text,tools") and "open_url" in log[1]


# -- hands-free "Samantha, ..." mode -------------------------------------------
import pytest  # noqa: E402

from samantha.trigger import AlwaysTrigger, make_trigger, strip_name  # noqa: E402

NAMES = ["samantha", "jarvis", "jervis", "travis"]


@pytest.mark.parametrize("heard,command", [
    ("Samantha, open Safari.", "open Safari."),
    ("samantha open safari", "open safari"),
    ("Hey Jarvis, what time is it?", "what time is it?"),
    ("Open Safari, Samantha.", "Open Safari"),
    ("Travis, set the volume to 20.", "set the volume to 20."),
    ("Samantha.", ""),
    ("Samantha?", ""),
    ("Open Safari.", None),
    ("I was talking to someone else", None),
    ("Samanthaland is a place", None),  # name must be a whole word
    ("Charbis.", ""),  # a lone "Jarvis" as the speech model often hears it
    ("Chargus.", ""),
    ("Hey, Charges.", ""),
    ("Page Arvis.", ""),
    ("The charges are wrong.", None),  # only a lone word counts
    ("Charges", ""),
    ("Garbage.", None),
])
def test_strip_name(heard, command):
    assert strip_name(heard, NAMES) == command


def test_strip_name_without_names_keeps_text():
    assert strip_name("open safari", []) == "open safari"


def test_keyboard_shortcut_is_default_trigger():
    from samantha import config

    cfg = config.load()
    assert cfg["trigger"]["mode"] == "push" and cfg["trigger"]["shortcut"] == "<cmd_r>"
    assert isinstance(make_trigger({**cfg["trigger"], "mode": "always", "hotkey": None}), AlwaysTrigger)


@pytest.mark.parametrize("said", ["Goodbye Samantha.", "Goodbye, Samantha.", "bye samantha", "Quit, Samantha!"])
def test_quit_phrases(said):
    from samantha.main import QUIT

    assert QUIT.match(said)


# -- shortcut + name in one listener, menu bar app ------------------------------
def test_shortcut_press_makes_next_utterance_a_command(monkeypatch):
    import time as _time

    trig = AlwaysTrigger(hotkey=None, chime=False)
    assert not trig.take_press(_time.perf_counter())  # no press: name still needed
    trig.fire()
    assert trig.take_press(_time.perf_counter() + 1)  # utterance ended after the press
    assert not trig.pending  # used up


def test_shortcut_press_after_utterance_waits_for_next():
    import time as _time

    trig = AlwaysTrigger(hotkey=None, chime=False)
    ended = _time.perf_counter()
    trig.fire()
    assert not trig.take_press(ended - 1)  # that utterance was before the press
    assert trig.pending


def test_shortcut_press_expires(monkeypatch):
    import samantha.trigger as t

    trig = AlwaysTrigger(hotkey=None, chime=False)
    trig.fire()
    later = t.time.perf_counter() + 9
    monkeypatch.setattr(t.time, "perf_counter", lambda: later)
    assert not trig.take_press(None) and not trig.pending


def test_paused_wait_blocks_until_press():
    import threading as _th

    trig = AlwaysTrigger(hotkey=None, chime=False)
    trig.paused = True
    done = _th.Event()
    _th.Thread(target=lambda: (trig.wait(), done.set()), daemon=True).start()
    assert not done.wait(0.3)
    trig.fire()
    assert done.wait(2)


def test_single_instance(tmp_path):
    rumps = pytest.importorskip("rumps")  # noqa: F841  (menubar imports it)
    from samantha.menubar import single_instance

    first = single_instance(tmp_path / "j.lock")
    assert first is not None
    assert single_instance(tmp_path / "j.lock") is None
    first.close()
    assert single_instance(tmp_path / "j.lock") is not None


def test_tasks_panel_drops_a_task_that_finishes_while_it_is_drawn():
    """A task that finished during the panel's redraw used to stay on "Working" forever (its change was lost)."""
    pytest.importorskip("rumps")
    from types import SimpleNamespace

    from samantha.menubar import SamanthaApp

    task = SimpleNamespace(name="Skydive demo tool", status="running", started=0.0, finished=None, cost_usd=0.0,
                           est_usd=0.0, last_update="fetch: fetch", result="", error="", age=lambda: "43 s")
    manager = SimpleNamespace(tasks={"t": task}, running=lambda: [t for t in [task] if t.status == "running"])
    app = SimpleNamespace(task_manager=manager, task_lines=[], tasks_item=SimpleNamespace(title="", _menu=None,
                          clear=lambda: None, add=lambda _: None))

    class FakePanel:
        def __init__(self):
            self.tasks = []

        def set_tasks(self, rows):
            self.tasks = [r for r in rows if r["status"] in ("starting", "running")]
            if task.status == "running":  # the task finishes (and reports it) in the middle of the redraw
                task.status, task.finished = "done", 43.0
                SamanthaApp._on_tasks(app, manager)

    app.panel = FakePanel()
    app._panel = lambda: app.panel
    app._tasks_dirty = True
    SamanthaApp._refresh_tasks(app, None)
    assert app.panel.tasks and app._tasks_dirty  # still shown, but the change is remembered
    SamanthaApp._refresh_tasks(app, None)
    assert app.panel.tasks == []

    # And a stale row is reconciled against the real task list even with no change pending.
    app.panel.tasks = [{"name": "Skydive demo tool", "status": "running"}]
    app._tasks_dirty = False
    SamanthaApp._refresh_tasks(app, None)
    assert app.panel.tasks == []
