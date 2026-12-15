"""Samantha v2: guard routing, background task lifecycle, the read-back gate, the instant lane.

Uses fake Claude Code clients: nothing real is started, sent or spoken.
"""

import asyncio
import threading
import time

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolUseBlock

from samantha import instant
from samantha.agent_core import Gate, SentenceSplitter, is_send, readback, stream_turn
from samantha.conversation import Conversation, is_yes
from samantha.guard import Guard
from samantha.tasks import TaskManager, describe_tool
from samantha.tools import ToolCall


# -- fakes ----------------------------------------------------------------------
def delta(text):
    return StreamEvent(uuid="u", session_id="s", event={"type": "content_block_delta",
                                                         "delta": {"type": "text_delta", "text": text}})


def result(text=None, error=False, session="sess-1"):
    return ResultMessage(subtype="error" if error else "success", duration_ms=1, duration_api_ms=1,
                         is_error=error, num_turns=1, session_id=session, total_cost_usd=0.01, result=text)


class FakeClient:
    """Plays back a script per query: a list of messages, or a callable(prompt) -> list. `delay` per message."""

    def __init__(self, script, delay=0.0):
        self.script = script if callable(script) else (lambda p, s=script: s)
        self.delay = delay
        self.prompts = []
        self.connected = self.disconnected = self.interrupted = False
        self._queue = []

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.disconnected = True

    async def query(self, prompt):
        self.prompts.append(prompt)
        self._queue = list(self.script(prompt))

    async def interrupt(self):
        self.interrupted = True
        self._queue = [result("interrupted")]

    async def receive_response(self):
        while self._queue:
            await asyncio.sleep(self.delay)
            if not self._queue:
                break
            msg = self._queue.pop(0)
            yield msg
            if isinstance(msg, ResultMessage):
                return


@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


class Recorder(Conversation):
    def __init__(self, answers=()):
        self.said, self.news, self.questions = [], [], []
        super().__init__(speak=self.said.append, notify=lambda a, b: None)
        self.answers = list(answers)

    def announce(self, text):
        self.news.append(text)

    def ask(self, question, timeout=5):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else False


def run(coro):
    return asyncio.run(coro)


# -- streaming -------------------------------------------------------------------
def test_sentences_are_spoken_as_they_stream():
    split = SentenceSplitter()
    assert split.feed("Hi Alex. The fix") == ["Hi Alex."]
    assert split.feed(" is done! All 42 tests pass") == ["The fix is done!"]
    assert split.flush() == ["All 42 tests pass"]


def test_stream_turn_streams_partial_text_and_collects_tools():
    said = []
    client = FakeClient([delta("Checking your "), delta("calendar. You have two "), delta("meetings."),
                         AssistantMessage(content=[ToolUseBlock(id="1", name="mcp__gcal__list", input={}),
                                                   TextBlock("Checking your calendar. You have two meetings.")],
                                          model="m"),
                         result()])
    res = run(stream_turn(client, "what's on tomorrow", on_sentence=said.append))
    assert said == ["Checking your calendar.", "You have two meetings."]
    assert res.tools == ["mcp__gcal__list"] and res.session_id == "sess-1"
    assert res.first_text_s is not None


def test_stream_turn_without_partials_speaks_text_blocks():
    said = []
    client = FakeClient([AssistantMessage(content=[TextBlock("Done. Playing it now.")], model="m"), result()])
    run(stream_turn(client, "x", on_sentence=said.append))
    assert said == ["Done.", "Playing it now."]


# -- the gate: read-back before sending ---------------------------------------------
SLACK = "mcp__claude_ai_Slack__slack_send_message"


def test_sends_are_recognized():
    assert is_send(SLACK)
    assert is_send("mcp__claude_ai_Gmail__send_email")
    assert is_send("mcp__superset__sessions_send")
    assert is_send("mcp__samantha__message_claude_session")
    assert not is_send("mcp__claude_ai_Slack__slack_search_users")
    assert not is_send("mcp__claude_ai_Slack__slack_read_channel")


def test_readback_has_exact_recipient_and_text():
    q = readback(SLACK, {"channel_id": "Ola", "message": "I'm running ten minutes late"}, who="Task Late note")
    assert q == ('Task Late note: Send on Slack to Ola, word for word: "I\'m running ten minutes late". '
                 'Should I send it?')


def test_gate_blocks_send_without_yes_and_asks_again_when_text_changes():
    asked = []
    answers = [False, True, True]
    gate = Gate(confirm=lambda q: (asked.append(q), answers.pop(0))[1])
    ok, _ = run(gate.decide(SLACK, {"channel_id": "Ola", "message": "late"}))
    assert not ok and "late" in asked[-1]
    ok, _ = run(gate.decide(SLACK, {"channel_id": "Ola", "message": "late"}))
    assert ok
    ok, _ = run(gate.decide(SLACK, {"channel_id": "Ola", "message": "very late"}))
    assert ok and len(asked) == 3 and "very late" in asked[-1]


def test_gate_does_not_ask_twice_for_the_same_call():
    asked = []
    gate = Gate(confirm=lambda q: (asked.append(q), True)[1])
    call = (SLACK, {"channel_id": "Ola", "message": "hi"})
    assert run(gate.decide(*call))[0] and run(gate.decide(*call))[0]
    assert len(asked) == 1  # hook + permission callback = one question


def test_gate_hook_denies_in_dry_run():
    gate = Gate(confirm=lambda q: True, dry_run=True)
    out = run(gate.hook({"tool_name": SLACK, "tool_input": {"message": "x"}}, None, None))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_gate_lookups_run_without_asking():
    gate = Gate(confirm=lambda q: pytest.fail("should not ask"))
    for name, inp in [("Read", {}), ("mcp__claude_ai_Slack__slack_search_users", {}),
                      ("mcp__samantha__spotify_control", {"action": "pause"}), ("mcp__samantha__start_task", {}),
                      ("Bash", {"command": "git status"}), ("Bash", {"command": "paradev projects list --json"})]:
        assert run(gate.decide(name, inp))[0], name


def test_worker_edits_only_inside_worktrees(tmp_path):
    asked = []
    gate = Gate(confirm=lambda q: (asked.append(q), False)[1], worker=True, write_roots=[str(tmp_path)])
    assert run(gate.decide("Edit", {"file_path": str(tmp_path / "app/x.py")}))[0]
    assert not run(gate.decide("Edit", {"file_path": "/Users/alex/Acme/acme/x.py"}))[0]
    assert run(gate.decide("Bash", {"command": "npm test"}))[0]
    assert not run(gate.decide("Bash", {"command": "git push origin main"}))[0]
    assert not run(gate.decide("Bash", {"command": "rm -rf build"}))[0]
    assert len(asked) == 3


def test_guard_cannot_edit_or_run_commands_without_asking():
    asked = []
    gate = Gate(confirm=lambda q: (asked.append(q), False)[1])
    assert not run(gate.decide("Edit", {"file_path": "/tmp/x"}))[0]
    assert not run(gate.decide("Bash", {"command": "npm test"}))[0]
    assert len(asked) == 2


# -- conversation -----------------------------------------------------------------
def test_yes_detection():
    assert is_yes("Yes, send it") and is_yes("yeah") and is_yes("go ahead") and is_yes("That's right")
    assert not is_yes("no") and not is_yes("") and not is_yes("not yet")


def test_question_blocks_until_answered():
    conv = Conversation(speak=lambda t: None)
    out = []
    th = threading.Thread(target=lambda: out.append(conv.ask("Send it?", timeout=5)))
    th.start()
    for _ in range(100):
        if conv.has_question():
            break
        time.sleep(0.01)
    assert conv.attention.is_set()
    q = conv.next_question()
    conv.resolve(q, "yes please")
    th.join(2)
    assert out == [True]


# -- guard --------------------------------------------------------------------------
def make_guard(loop, script, conv=None, delay=0.0):
    conv = conv or Recorder()
    clients = []

    def factory(opts):
        c = FakeClient(script, delay)
        clients.append(c)
        return c

    g = Guard({"timeout_s": 10}, loop, conv, options_factory=lambda gate: None, snapshot=lambda: "Time: 21:00",
              client_factory=factory)
    return g, conv, clients


def test_guard_speaks_streamed_answer_with_mac_context(loop):
    g, conv, clients = make_guard(loop, [delta("It's nine. "), delta("Anything else?"), result()])
    res = g.ask("what time is it")
    assert conv.said == ["It's nine.", "Anything else?"]
    assert clients[0].prompts[0].startswith("<mac>\nTime: 21:00\n</mac>\nwhat time is it")
    assert not res.error and not g.busy


def test_guard_says_something_when_answer_is_empty(loop):
    g, conv, _ = make_guard(loop, [result(error=True)])
    g.ask("x")
    assert conv.said == ["Sorry, that didn't work."]


def test_guard_cancel_interrupts(loop):
    g, conv, clients = make_guard(loop, [delta("One. ")] + [delta("x ")] * 200 + [result()], delay=0.01)
    fut = g.submit("long answer")
    time.sleep(0.2)
    g.cancel()
    with pytest.raises(BaseException):
        fut.result(3)
    time.sleep(0.2)
    assert clients[0].interrupted and not g.busy


# -- tasks ----------------------------------------------------------------------------
def make_manager(loop, script, conv=None, delay=0.0, **cfg):
    conv = conv or Recorder()
    clients = []

    def factory(opts):
        c = FakeClient(script, delay)
        clients.append(c)
        return c

    m = TaskManager({"max_tasks": 2, "task_update_s": 0, **cfg}, loop, conv, options_factory=lambda gate, resume: resume,
                    client_factory=factory)
    return m, conv, clients


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_task_lifecycle_started_progress_done(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    script = [AssistantMessage(content=[ToolUseBlock(id="1", name="Bash", input={"command": "pytest -q"})], model="m"),
              AssistantMessage(content=[TextBlock("Fixed the bug. All 42 tests pass. Branch is samantha/fix.")],
                               model="m"),
              result("Fixed the bug. All 42 tests pass. Branch is samantha/fix.")]
    m, conv, clients = make_manager(loop, script, delay=0.05)
    m.cfg["task_keep_alive_s"] = 0  # closes right after finishing
    assert "Started" in m.start("Globex fix", "fix it")
    assert wait_for(lambda: m.tasks["globex fix"].status == "done")
    assert conv.news[0] == "Started Globex fix."
    assert conv.news[-1] == "Globex fix is done. Fixed the bug. All 42 tests pass. Branch is samantha/fix."
    t = m.tasks["globex fix"]
    assert t.session_id == "sess-1" and t.tools == ["Bash"] and clients[0].disconnected
    assert (tmp_path / "logs" / "tasks.csv").exists()


def test_task_failure_is_reported(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, _ = make_manager(loop, [result(error=True)])
    m.start("Broken", "x")
    assert wait_for(lambda: m.tasks["broken"].status == "failed")
    assert conv.news[-1].startswith("Broken failed:")


def test_task_cancel(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, _ = make_manager(loop, [delta("x")] * 500 + [result()], delay=0.01)
    m.start("Research", "x")
    assert wait_for(lambda: m.tasks["research"].status == "running")
    assert m.cancel("research") == "Cancelled Research."
    assert wait_for(lambda: m.tasks["research"].finished is not None)
    assert m.tasks["research"].status == "cancelled"


def test_max_concurrent_tasks(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, _ = make_manager(loop, [delta("x")] * 500 + [result()], delay=0.01)
    m.start("one", "x"), m.start("two", "x")
    assert "already running" in m.start("three", "x")
    assert "already running" in m.start("one", "x")
    m.cancel_all()


def test_message_to_finished_task_resumes_its_session(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, clients = make_manager(loop, [AssistantMessage(content=[TextBlock("Done.")], model="m"), result("Done.")],
                                    task_keep_alive_s=0)  # closed after finishing -> resumed from its session
    m.start("Notes", "x")
    assert wait_for(lambda: m.tasks["notes"].status == "done")
    assert m.message("notes", "also add a title").startswith("Continuing")
    assert wait_for(lambda: len(clients) == 2 and m.tasks["notes"].status == "done")
    assert clients[1].prompts == ["also add a title"]


def test_progress_updates_are_throttled_and_only_on_change(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, _ = make_manager(loop, [delta("x")] * 5000 + [result()], delay=0.01)
    m.start("Build", "x")
    assert wait_for(lambda: m.tasks["build"].status == "running")
    t = m.tasks["build"]
    t.last_update = "running the tests"
    assert wait_for(lambda: "Build: running the tests." in conv.news, timeout=8)
    n = len(conv.news)
    time.sleep(6)
    assert len(conv.news) == n  # nothing new to say -> silence
    m.cancel_all()


def test_progress_phrases():
    assert describe_tool("Bash", {"command": "npm test"}) == "running the tests"
    assert describe_tool("Edit", {"file_path": "/a/b/app.py"}) == "editing app.py"
    assert describe_tool("mcp__claude_ai_Slack__slack_read_channel", {}) == "Slack: slack read channel"


# -- instant lane ------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Pause.", ToolCall("spotify_control", {"action": "pause"})),
    ("skip this song", ToolCall("spotify_control", {"action": "next"})),
    ("volume 30", ToolCall("set_volume", {"level": 30})),
    ("set the volume to fifty percent", ToolCall("set_volume", {"level": 50})),
    ("what time is it?", ToolCall("get_time_or_date", {})),
    ("stop", "stop"),
    ("Play Blinding Lights", None),
    ("send a message to Ola saying I'm late", None),
])
def test_instant_lane(text, expected):
    assert instant.match(text) == expected


# -- the voice loop, with fake mic/speaker/guard ------------------------------------------
def test_voice_loop_routes_commands_and_answers_questions(monkeypatch):
    import numpy as np

    import samantha.assistant as A
    import samantha.stt as stt
    import samantha.trigger as trig
    import samantha.tts as tts

    spoken, handled = [], []
    utterances = iter(["Samantha, pause", "Samantha, send Ola a message", "yes", "goodbye Samantha"])

    class FakeListener:
        def __init__(self, cfg):
            self.wake = self.source = None
            self.last_peak = 0.5

        def load(self):
            pass

        def record(self, on_start=None, abort=None, idle_s=None, on_wake=None, wake_level=0.5):
            self.current = next(utterances, "goodbye Samantha")
            return np.ones(16000, dtype=np.float32), {"speech_start": time.perf_counter(),
                                                       "vad_end": time.perf_counter(), "wake": 0.9}

        def transcribe(self, audio):
            return self.current

        transcribe_start = transcribe

    class FakeSpeaker:
        speaking = False
        first_audio_at = None

        def __init__(self, cfg):
            pass

        def load(self):
            pass

        def speak(self, t):
            spoken.append(t)

        def wait(self):
            pass

        def stop(self):
            pass

        def reset_timer(self):
            pass

    class FakeTrigger:
        def wait(self):
            pass

        def describe(self):
            return "Say Samantha."

    class FakeAssistant:
        def __init__(self, cfg, conv):
            self.conv = conv
            self.busy = False
            self.tasks = type("T", (), {"cancel_all": lambda self: None, "on_change": None})()

        def start(self):
            pass

        def stop(self):
            pass

        def handle(self, text, heard_at=None, on_done=None):
            handled.append(text)
            if "send" in text:  # the guard asks for a read-back confirmation from another thread
                out = []
                th = threading.Thread(target=lambda: out.append(self.conv.ask('Send on Slack to Ola: "hi"?')))
                th.start()
                for _ in range(100):
                    if self.conv.has_question():
                        break
                    time.sleep(0.01)
                self.answers = out
                return "guard"
            return "instant"

    monkeypatch.setattr(stt, "Listener", FakeListener)
    monkeypatch.setattr(tts, "Speaker", FakeSpeaker)
    monkeypatch.setattr(trig, "make_trigger", lambda cfg, dev=None: FakeTrigger())
    monkeypatch.setattr(A, "Assistant", FakeAssistant)
    monkeypatch.setattr(A, "tick", lambda cfg: None)
    cfg = {"stt": {"capture": "mic"}, "tts": {}, "log_dir": "logs",
           "trigger": {"mode": "always", "names": ["samantha"], "wake_model": False}, "agent": {"greeting": False}}
    A.run_voice(cfg)
    assert handled == ["pause", "send Ola a message"]
    assert 'Send on Slack to Ola: "hi"?' in spoken and spoken[-1] == "Goodbye."


# -- push to talk ---------------------------------------------------------------------------
class FakeKeyListener:
    def __init__(self, on_press, on_release):
        self.on_press, self.on_release = on_press, on_release
        self.daemon = False

    def start(self):
        pass

    def stop(self):
        pass

    def canonical(self, key):  # pynput's own mapping (no listener is started)
        from pynput import keyboard

        return keyboard.Listener().canonical(key)


def ptt(hotkey="<cmd_r>"):
    from samantha.trigger import PushToTalkTrigger

    t = PushToTalkTrigger(hotkey, listener_factory=lambda **kw: FakeKeyListener(**kw))
    return t, t._listener


def test_tap_is_listen_until_silence():
    from pynput.keyboard import Key

    t, kb = ptt()
    kb.on_press(Key.cmd_r)
    assert t.wait(0.1) and t.state == "down"
    kb.on_release(Key.cmd_r)
    assert t.state == "tap"


def test_hold_is_talk_while_holding(monkeypatch):
    from pynput.keyboard import Key

    t, kb = ptt()
    kb.on_press(Key.cmd_r)
    t._down_at -= 1.0  # held for a second
    kb.on_release(Key.cmd_r)
    assert t.state == "released"


def test_cmd_c_with_right_command_is_not_for_samantha():
    from pynput.keyboard import Key, KeyCode

    t, kb = ptt()
    kb.on_press(Key.cmd_r)
    kb.on_press(KeyCode.from_char("c"))
    kb.on_release(KeyCode.from_char("c"))
    kb.on_release(Key.cmd_r)
    assert t.state == "cancel"


def test_other_keys_alone_do_nothing():
    from pynput.keyboard import Key, KeyCode

    t, kb = ptt()
    kb.on_press(Key.cmd)  # left Command
    kb.on_press(KeyCode.from_char("v"))
    assert not t.wait(0.05) and t.state == "idle"


def test_combo_shortcut_works_like_a_tap():
    from pynput.keyboard import Key, KeyCode

    t, kb = ptt("<ctrl>+<alt>+<space>")
    for k in (Key.ctrl, Key.alt, Key.space):
        kb.on_press(k)
    assert t.wait(0.1) and t.state == "tap"


def test_switching_shortcut_live():
    from pynput.keyboard import Key

    t, _ = ptt()
    assert t.set_hotkey("<ctrl_r>")
    t._listener.on_press(Key.ctrl_r)
    assert t.wait(0.1)


def test_record_ptt_discards_cancelled_and_keeps_held(monkeypatch):
    import numpy as np

    from samantha.stt import FRAME, Listener

    class Src:
        def stream(self, cb):
            class S:
                def __enter__(s):
                    for _ in range(10):
                        cb(np.full((FRAME, 1), 0.01, dtype=np.float32), FRAME, None, None)
                    return s

                def __exit__(s, *a):
                    pass
            return S()

    lst = Listener({"vad_threshold": 0.5, "silence_ms": 700, "max_seconds": 15, "no_speech_timeout_s": 8})
    lst.vad = lambda f: 0.0
    lst.vad.reset = lambda: None
    lst.source = Src()
    trig = type("T", (), {"state": "released"})()
    audio, _ = lst.record_ptt(trig)
    assert audio is not None and len(audio) == 10 * FRAME
    trig.state = "cancel"
    audio, _ = lst.record_ptt(trig)
    assert audio is None


def test_push_loop_records_on_shortcut_and_skips_cancelled(monkeypatch):
    import numpy as np

    import samantha.assistant as A

    handled = []
    presses = iter([True, True, False, KeyboardInterrupt])
    results = iter([None, np.ones(16000, dtype=np.float32)])  # 1st: Cmd+C (cancelled), 2nd: real

    class Trig:
        pressed = threading.Event()
        state = "tap"

        def wait(self, timeout=None):
            p = next(presses)
            if p is KeyboardInterrupt:
                raise KeyboardInterrupt
            return p

    class Lst:
        def record_ptt(self, trig, max_s=60):
            return next(results), {"vad_end": time.perf_counter()}

        def record(self, **kw):
            return np.zeros(0, dtype=np.float32), {"aborted": 1.0}

        def transcribe(self, audio):
            return "pause"

    class Spk:
        speaking = False
        first_audio_at = None

        def speak(self, t):
            pass

        def stop(self):
            pass

        def wait(self):
            pass

        def reset_timer(self):
            pass

    class J:
        busy = False

        def handle(self, text, heard_at=None, on_done=None):
            handled.append(text)
            return "instant"

    monkeypatch.setattr(A, "tick", lambda cfg: None)
    conv = Conversation(speak=lambda t: None)
    A._push_loop({}, J(), conv, Lst(), Spk(), Trig(), lambda s: None, lambda: "", 6)
    assert handled == ["pause"]


def test_own_voice_is_recognised():
    from samantha.assistant import echo_of

    said = ["I have Spotify controls, like play, pause, skip and playing a link."]
    assert echo_of("I have Spotify controls like play, pause,", said)
    assert not echo_of("Play my liked songs on Spotify", said)
    assert not echo_of("yes", [])


def test_guard_logs_each_turns_share_of_usage(loop):
    script = iter([[delta("A."), result()], [delta("B."), result()]])
    totals = iter([0.10, 0.12])

    def turn(prompt):
        msgs = next(script)
        msgs[-1].total_cost_usd = next(totals)
        return msgs

    g, conv, _ = make_guard(loop, turn)
    assert round(g.ask("a").cost_usd, 3) == 0.10
    assert round(g.ask("b").cost_usd, 3) == 0.02


def test_dry_run_workers_cannot_run_commands_or_edit(tmp_path):
    gate = Gate(confirm=lambda q: True, worker=True, write_roots=[str(tmp_path)], dry_run=True)
    assert not run(gate.decide("Bash", {"command": "paradev ws create --local --name x"}))[0]
    assert not run(gate.decide("Edit", {"file_path": str(tmp_path / "a.py")}))[0]
    assert run(gate.decide("Bash", {"command": "git status"}))[0]


def test_worker_auto_tools_and_sends_still_ask(tmp_path):
    from samantha import config

    auto = config.load()["agent"]["worker_auto"]
    asked = []
    gate = Gate(confirm=lambda q: asked.append(q) or False, worker=True, auto_tools=auto)
    ok = lambda t: run(gate.decide(t, {}))[0]  # noqa: E731
    assert ok("mcp__playwright__browser_navigate")
    assert ok("mcp__apple_mail__apple_mail_search_messages")
    assert ok("mcp__weather__weather_forecast")
    assert not ok("mcp__playwright__browser_run_code_unsafe")
    assert not ok("mcp__files__write_file")
    assert not ok("mcp__files__move_file")
    assert not ok("mcp__apple_mail__apple_mail_send_message")
    assert len(asked) == 4
    guard = Gate(confirm=lambda q: False, auto_tools=auto)  # browsing needs no yes (2026-12-13), running code does
    assert run(guard.decide("mcp__playwright__browser_navigate", {}))[0]
    assert not run(guard.decide("mcp__playwright__browser_run_code_unsafe", {}))[0]


def test_worker_servers_file_loads(tmp_path):
    from samantha.agent_tools import load_worker_servers

    f = tmp_path / "m.json"
    f.write_text('{"_comment": "x", "time": {"command": "uvx", "args": ["mcp-server-time"]}}')
    assert list(load_worker_servers(f)) == ["time"]
    assert load_worker_servers(tmp_path / "missing.json") == {}


def test_deleting_always_needs_a_spoken_yes(tmp_path):
    asked = []
    for gate in (Gate(confirm=lambda q: asked.append(q) or False),
                 Gate(confirm=lambda q: asked.append(q) or False, worker=True, write_roots=[str(tmp_path)],
                      auto_tools=[r"^mcp__"])):
        for cmd in ("rm -rf build", "git branch -D feat", "git worktree remove ../w", "git clean -fdx",
                    "git reset --hard HEAD~1", "find . -delete", f"cd {tmp_path} && rm a.py", "trash x",
                    'osascript -e "tell app \\"Reminders\\" to delete reminder 1"'):
            assert not run(gate.decide("Bash", {"command": cmd}))[0], cmd
        for tool in ("mcp__claude_ai_Slack__slack_delete_message", "mcp__apple_notes__apple_notes_delete_note",
                     "mcp__superset__workspaces_delete", "mcp__superset__automations_archive",
                     "mcp__x__remove_from_playlist", "mcp__x__unlike_track", "mcp__x__clear_queue"):
            assert not run(gate.decide(tool, {}))[0], tool
        assert not run(gate.decide("mcp__samantha__spotify_control", {"action": "remove"}))[0]
    assert all("to delete something" in q and q.endswith("Is that okay?") and "rm " not in q for q in asked)
    assert len(asked) == 2 * 17


def test_delete_rule_leaves_normal_work_alone(tmp_path):
    gate = Gate(confirm=lambda q: False, worker=True, write_roots=[str(tmp_path)])
    for cmd in ("git status", "git branch", "docker run --rm img", "npm run format", "pytest -q", "grep -r delete ."):
        assert run(gate.decide("Bash", {"command": cmd}))[0], cmd
    assert run(gate.decide("mcp__samantha__cancel_task", {"name": "x"}))[0]


def test_dry_run_never_deletes_even_when_yes():
    gate = Gate(confirm=lambda q: True, dry_run=True)
    assert not run(gate.decide("Bash", {"command": "rm -rf /tmp/x"}))[0]
    assert not run(gate.decide("mcp__files__delete_file", {}))[0]


def test_inherited_claude_code_session_env_is_dropped(monkeypatch):
    import os

    from samantha.main import clean_inherited_env

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("HOME_KEEP_ME", "1")
    clean_inherited_env()
    assert "CLAUDE_CODE_SESSION_ID" not in os.environ and "CLAUDECODE" not in os.environ
    assert os.environ["HOME_KEEP_ME"] == "1"


def test_transcript_has_only_the_conversation(tmp_path):
    from samantha import transcript

    path = tmp_path / "transcript.log"
    transcript.setup(path)
    try:
        transcript.you("What time is it?")
        transcript.samantha("It's 23:40.")
        transcript.note("interrupted")
        transcript.you("Thanks")
        transcript.samantha("")
    finally:
        transcript.setup(None)
    lines = path.read_text().splitlines()
    body = [ln[10:] for ln in lines if ln]
    assert body == ["You: What time is it?", "Samantha: It's 23:40.", "(interrupted)", "You: Thanks"]
    assert lines[0] == "" and lines[4] == ""           # a blank line before each exchange
    assert all(ln[2] == ":" and ln[8:10] == "  " for ln in lines if ln)  # HH:MM:SS stamp


def test_spoken_sentences_go_to_the_transcript(tmp_path):
    from samantha import transcript
    from samantha.tts import Speaker

    transcript.setup(tmp_path / "t.log")
    try:
        sp = Speaker.__new__(Speaker)
        sp.history, sp._gen = [], 0
        sp._text_q = type("Q", (), {"put": lambda self, x: None})()
        sp._lock = __import__("threading").Lock()
        sp._pending = 0
        sp._idle = __import__("threading").Event()
        sp.speak("Started the Globex login test.")
    except AttributeError:
        pass
    finally:
        transcript.setup(None)
    assert "Samantha: Started the Globex login test." in (tmp_path / "t.log").read_text()


def test_spotify_playlist_tool_is_dry_run_safe_and_native(monkeypatch):
    from samantha.tools import TOOLS, macos
    from samantha.tools.media import spotify_playlist

    monkeypatch.setattr(macos, "DRY_RUN", True)
    assert "spotify_playlist" in TOOLS
    assert spotify_playlist("create", "Gym", ["Strobe deadmau5"]).startswith("(dry run)")
    from samantha import config
    assert "claude_ai_Spotify" in config.load()["agent"]["mcp_exclude"]


def test_create_playlist_searches_songs_and_adds_them():
    from samantha.spotify import Spotify

    calls = []

    class Fake(Spotify):
        def __init__(self):
            pass

        def api(self, method, path, params=None, json=None):
            calls.append((method, path, json))
            return {"id": "PL1"} if path == "/me/playlists" else {}

        def search(self, query, kind=None):
            if "nothing" in query:
                from samantha.tools.macos import ActionError
                raise ActionError("no")
            return {"uri": f"spotify:track:{query[:3]}", "name": query}

    out = Fake().create_playlist("Gym", ["Strobe deadmau5", "Levels Avicii", "nothing here"])
    assert ("POST", "/me/playlists", {"name": "Gym", "public": False, "description": "Made by Samantha"}) in calls
    assert ("POST", "/playlists/PL1/items", {"uris": ["spotify:track:Str", "spotify:track:Lev"]}) in calls
    assert "2 songs" in out and "couldn't find 1" in out


def test_echo_of_samantha_is_not_a_command():
    from samantha.assistant import echo_of

    said = ["I couldn't create it.", "The Spotify connector needs you to sign in again, which you can do."]
    heard = "I couldn't create it. The Spotify connector needs you to sign in again."
    assert echo_of(heard, said) or echo_of(heard, [" ".join(said)])


def test_unclear_answer_is_not_a_yes_but_says_so():
    from samantha.assistant import NO
    from samantha.conversation import is_yes

    assert not is_yes("Let's go!") and not NO.match("Let's go!")   # -> "I didn't hear a clear yes"
    assert NO.match("no, don't")


def test_toggle_second_tap_stops_and_other_keys_dont():
    from pynput.keyboard import Key, KeyCode

    t, kb = ptt()
    assert t.toggle
    kb.on_press(Key.cmd_r); kb.on_release(Key.cmd_r)
    assert t.wait(0.1) and t.state == "tap"
    kb.on_press(KeyCode.from_char("a")); kb.on_release(KeyCode.from_char("a"))   # typing while thinking
    assert t.state == "tap"
    kb.on_press(Key.cmd_r)
    assert t.state == "stopped" and not t.wait(0.05)   # the stop press is not a new recording
    kb.on_release(Key.cmd_r)
    assert t.state == "stopped"


def test_toggle_records_through_silence_until_second_tap():
    import numpy as np

    from samantha.stt import FRAME, Listener

    trig = type("T", (), {"state": "tap", "toggle": True})()

    class Src:
        def stream(self, cb):
            class S:
                def __enter__(s):
                    for i in range(60):  # silence the whole time: auto mode would have stopped
                        cb(np.zeros((FRAME, 1), dtype=np.float32), FRAME, None, None)
                    trig.state = "stopped"
                    return s

                def __exit__(s, *a):
                    pass
            return S()

    lst = Listener({"vad_threshold": 0.5, "silence_ms": 100, "max_seconds": 15, "no_speech_timeout_s": 0.2})
    lst.vad = lambda f: 0.0
    lst.vad.reset = lambda: None
    lst.source = Src()
    audio, tm = lst.record_ptt(trig, max_s=180)
    assert len(audio) == 60 * FRAME and "max" not in tm and trig.state == "idle"


def test_long_recordings_are_split_at_quiet_points():
    import numpy as np

    from samantha.stt import SAMPLE_RATE, split_long

    sr = SAMPLE_RATE
    audio = np.full(sr * 120, 0.5, dtype=np.float32)
    audio[int(sr * 41): int(sr * 41.3)] = 0.0  # a pause near the first 45 s mark
    parts = split_long(audio)
    assert len(parts) >= 2 and sum(map(len, parts)) == len(audio)
    assert abs(len(parts[0]) / sr - 41.15) < 0.2
    assert split_long(audio[: sr * 30])[0] is not None and len(split_long(audio[: sr * 30])) == 1



def test_follow_up_reuses_the_live_session(loop, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, clients = make_manager(loop, [AssistantMessage(content=[TextBlock("Done.")], model="m"), result("Done.")])
    m.start("Notes", "x")
    assert wait_for(lambda: m.tasks["notes"].status == "done")
    assert m.tasks["notes"].client is not None
    assert m.message("notes", "also add a title").startswith("Continuing")
    assert wait_for(lambda: m.tasks["notes"].status == "done" and len(clients[0].prompts) == 2)
    assert len(clients) == 1 and clients[0].prompts == ["x", "also add a title"]   # no new process
    m.cancel_all()


def test_spoken_summary_never_stops_mid_word():
    from samantha.tasks import speakable_summary

    long = ("I found the Acme repo and this month's registry papers, which list Per Larsen as managing "
            "director and chair and you as a board member, with the [green brackets] marking what you still "
            "need to fill in, like the meeting date, your plan for sales and how much time you can give it.")
    out, more = speakable_summary(long)
    assert out.endswith(".") and "[" not in out and len(out) <= 262 and more
    out, more = speakable_summary("Done. The deck is in Paper.\nDetails:\n- slide 4: add [your plan]")
    assert out == "Done. The deck is in Paper." and more
    assert speakable_summary("Saved `notes.md` to **Documents**.")[0] == "Saved notes.md to Documents."


def test_cost_is_counted_once_across_follow_ups(loop, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    totals = iter([2.0, 2.1])  # the SDK reports the session's running total

    def res():
        r = result("Done.")
        r.total_cost_usd = next(totals)
        return r
    m, conv, clients = make_manager(loop, [AssistantMessage(content=[TextBlock("Done.")], model="m")],
                                    task_budget_usd=0)
    for c in [None]:
        pass
    m.tasks.clear()
    from samantha.tasks import Task
    t = Task(name="Deck", instructions="x")
    import asyncio as _a

    class C:
        prompts = []

        async def connect(self): pass

        async def disconnect(self): pass

        async def query(self, p): self.prompts.append(p)

        async def receive_response(self):
            yield AssistantMessage(content=[TextBlock("Done.")], model="m")
            yield res()
    m.client_factory = lambda opts: C()
    m.tasks["deck"] = t
    _a.run_coroutine_threadsafe(m._run(t, "x"), loop).result(5)
    _a.run_coroutine_threadsafe(m._run(t, "y"), loop).result(5)
    assert round(t.cost_usd, 2) == 2.1   # not 2.0 + 2.1
    m.cancel_all()


def test_budget_question_stops_an_expensive_task(loop, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    from samantha.agent_core import usage_cost

    big = {"cache_read_input_tokens": 1_000_000, "output_tokens": 30_000}
    assert round(usage_cost("claude-opus-5-5", big), 2) == 1.25
    assert usage_cost("claude-sonnet-5-5", big) < usage_cost("claude-opus-5-5", big)

    msg = AssistantMessage(content=[TextBlock("Working.")], model="claude-opus-5-5", usage=big)
    conv = Recorder()
    asked = []
    conv.ask = lambda q, timeout=120: asked.append(q) or False
    m, conv, clients = make_manager(loop, [msg, msg, result("Done.")], conv=conv, task_budget_usd=1.0)
    m.start("Deck", "x")
    assert wait_for(lambda: m.tasks["deck"].status == "cancelled")
    assert asked and "dollar" in asked[0] and "keep going" in asked[0]


def test_questions_are_plain_words_and_details_go_on_screen():
    from samantha.agent_core import Gate

    g = Gate(confirm=lambda q: False, who="Task Acme deck")
    cmd = {"command": "curl -s -X POST http://127.0.0.1:29979/mcp -d '{\"method\":\"tools/call\"}' | jq .",
           "description": "Add the title slide to the Paper deck"}
    q = g.question("Bash", cmd)
    assert str(q) == "The task Acme deck wants to add the title slide to the Paper deck. Is that okay?"
    assert "curl" not in q and "{" not in q and "curl" in q.details and "website" in q.explain
    q = g.question("Write", {"file_path": "/Users/x/Documents/Akmi-pitch.md", "content": "# Pitch"})
    assert str(q) == "The task Acme deck wants to save a new file Akmi-pitch.md in Documents. Is that okay?"
    q = g.question("Bash", {"command": "rm -rf ~/old", "description": "Remove the old build folder"})
    assert "delete" in q and "rm -rf" not in q and "rm -rf" in q.details
    q = Gate(confirm=lambda q: False).question("Bash", {"command": "ls -la | grep x"})
    assert str(q) == "I want to run a command on your Mac. Is that okay?"


def test_what_is_it_is_not_a_no():
    from samantha.conversation import classify

    assert classify("What are you asking?") == "explain"
    assert classify("what is it") == "explain"
    assert classify("Yes, go ahead") == "yes"
    assert classify("yes but what does it do") == "explain"
    assert classify("No.") == "no" and classify("don't") == "no"
    assert classify("Let's go!") == "unclear"
    assert classify("") == "none"


def test_question_loop_explains_then_takes_a_clear_yes(monkeypatch):
    """Simulates the voice loop's question handling with typed answers (no audio)."""
    import threading

    from samantha.agent_core import Ask
    from samantha.conversation import Conversation, Question, classify

    q = Question("The task wants to add a slide. Is that okay?", details="curl ...", explain="It adds a slide.")
    answers = iter(["What are you asking?", "yes"])
    said, shown = [], []

    # same logic as assistant._push_loop.handle_question, driven by typed answers
    rounds = 0
    shown.append(q.details)
    said.append(q.text)
    while not q.done.is_set():
        a = next(answers)
        kind = classify(a)
        if kind in ("yes", "no", "none") or rounds >= 3:
            Conversation.resolve(q, a if kind == "yes" else "")
            break
        rounds += 1
        said.append(q.explain if kind == "explain" else "Sorry, was that a yes or a no?")
    assert q.answer is True and said[1] == "It adds a slide." and shown == ["curl ..."]
    assert isinstance(Ask("x", "d", "e"), str) and threading


def test_vocabulary_fixes_mishearings_and_learns(tmp_path):
    from samantha import vocabulary

    words = {"Acme": ["Akmi", "Akmee's"], "Globex": ["Globecks"], "Samantha": ["Jervis"]}
    assert vocabulary.correct("Open the Akmi repo", words) == "Open the Acme repo"
    assert vocabulary.correct("check the Akmee's pitch", words) == "check the Acme pitch"
    assert vocabulary.correct("Hey Jervis, open Globecks", words) == "Hey Samantha, open Globex"
    assert vocabulary.correct("Make it coaxial and cost less", words) == "Make it coaxial and cost less"
    p = tmp_path / "vocabulary.yaml"
    p.write_text("# my words\nwords:\n  Acme: [Akmi]\n")
    assert "Acme" in vocabulary.add("acme", "Quacks", path=p)
    vocabulary.add("Paradev", "Paradov", path=p)
    w = vocabulary.load(p)
    assert w["Acme"] == ["Akmi", "Quacks"] and w["Paradev"] == ["Paradov"]
    assert p.read_text().startswith("# my words")


def test_rename_task(loop, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    m, conv, clients = make_manager(loop, [AssistantMessage(content=[TextBlock("Done.")], model="m"), result("Done.")])
    m.start("Akmi deck", "x")
    assert wait_for(lambda: m.tasks["akmi deck"].status == "done")
    assert m.rename("akmi", "Acme deck") == "Renamed Akmi deck to Acme deck."
    assert "acme deck" in m.tasks and "akmi deck" not in m.tasks
    m.cancel_all()


def test_coding_tasks_get_the_stronger_model(loop, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    seen = []
    m, conv, clients = make_manager(loop, [AssistantMessage(content=[TextBlock("Done.")], model="m"), result("Done.")],
                                    worker_coding_model="big-model")
    m.options_factory = lambda gate, resume, model=None: seen.append(model)
    m.start("Deck", "x")
    m.start("Globex fix", "y", kind="coding")
    assert wait_for(lambda: len(seen) == 2)
    assert sorted(map(str, seen)) == ["None", "big-model"]
    m.cancel_all()


def test_a_yes_covers_that_kind_of_step_for_the_rest_of_the_task():
    asked = []
    gate = Gate(confirm=lambda q: (asked.append(q), True)[1], who="Task Shoes", worker=True)
    upd = "mcp__apple_notes__apple_notes_update_note"
    assert run(gate.decide(upd, {"title": "Christmas Wishlist", "body": "a"}))[0]
    assert run(gate.decide(upd, {"title": "Christmas Wishlist", "body": "b"}))[0]
    assert len(asked) == 0  # changing a note is what was asked: no yes needed (the user's rule, 2026-12-13)
    # sends, deletes and terminal commands are still asked every time
    run(gate.decide(SLACK, {"channel_id": "Ola", "message": "x"}))
    run(gate.decide(SLACK, {"channel_id": "Ola", "message": "y"}))
    run(gate.decide("mcp__apple_notes__apple_notes_delete_notes", {"title": "x"}))
    run(gate.decide("mcp__apple_notes__apple_notes_delete_notes", {"title": "x2"}))
    assert len(asked) == 4


def test_guard_yes_expires():
    gate = Gate(confirm=lambda q: True, remember_s=0.0)
    run(gate.decide("mcp__samantha__edit_note", {"title": "a", "text": "x"}))
    assert not gate._covered("mcp__samantha__edit_note", {"title": "a", "text": "y"})


def test_questions_say_the_purpose_not_the_tool_name():
    gate = Gate(confirm=lambda q: True, who="Task Shoes", worker=True)
    run(gate.decide("mcp__playwright__browser_navigate", {"url": "https://www.fjellsport.no/klatresko"}))
    q = gate.question("mcp__playwright__browser_run_code", {"code": "x"})
    assert "fjellsport.no" in q and "playwright" not in q.lower()
    q = gate.question("mcp__apple_reminders__apple_reminders_create_reminder", {"title": "Buy shoes"})
    assert q.startswith("The task Shoes wants to add a reminder \"Buy shoes\"")
    q = gate.question("mcp__weird__frobnicate_widget", {})
    assert "weird" in q and "__" not in q


def test_finished_tasks_survive_a_restart(loop, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAMANTHA_LOG_DIR", str(tmp_path / "logs"))
    script = [AssistantMessage(content=[TextBlock("Found five shoes.\n\nDetails:\n- Solution Comp")], model="m"),
              result("Found five shoes.\n\nDetails:\n- Solution Comp")]
    m, conv, clients = make_manager(loop, script)
    m.cfg["task_keep_alive_s"] = 0
    m.start("Shoe research", "find shoes")
    assert wait_for(lambda: m.tasks["shoe research"].status == "done")
    m2, _, _ = make_manager(loop, script)
    assert "shoe research" in m2.tasks and "Solution Comp" in m2.status("shoe")
    assert m2.tasks["shoe research"].session_id == "sess-1"


def test_only_sends_deletes_money_and_risky_commands_ask():
    """The user's rule (2026-12-13): everything else runs without a question."""
    from samantha import uiax

    uiax._last_app[0] = "TextEdit"  # an app with no API: driving its window is the way
    asked = []
    gate = Gate(confirm=lambda q: asked.append(q) or True)
    for t, inp in [("mcp__samantha__ui_look", {}), ("mcp__samantha__ui_fill", {"field": "To", "text": "x"}),
                   ("mcp__samantha__ui_key", {"keys": "cmd+n"}), ("mcp__samantha__ui_menu", {"path": "File > New"}),
                   ("mcp__samantha__open_app", {"name": "Notes"}), ("mcp__samantha__quit_app", {"name": "Chrome"}),
                   ("mcp__samantha__edit_note", {"title": "a", "text": "b"}), ("Read", {"file_path": "/tmp/x"}),
                   ("mcp__claude_ai_Spotify__generate_playlist", {"prompt": "house"}),
                   ("mcp__claude_ai_Google_Calendar__create_event", {"summary": "Gym"}),
                   ("mcp__claude_ai_Linear__save_issue", {"title": "Bug"})]:
        assert run(gate.decide(t, inp))[0], t
    assert asked == []
    for t, inp in [("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "D1", "text": "hi"}),
                   ("mcp__claude_ai_Gmail__trash_message", {"id": "1"}),
                   ("mcp__claude_ai_Google_Calendar__create_event", {"summary": "Lunch", "attendees": ["o@x.no"]}),
                   ("mcp__claude_ai_Meta_Ads__ads_create_campaign", {"name": "x"}),
                   ("Bash", {"command": "rm -rf /tmp/x"})]:
        run(gate.decide(t, inp))
    assert len(asked) == 5


def test_share_and_install_still_ask_and_questions_read_well():
    from samantha import uiax
    from samantha.agent_core import plain_question

    for label in ("Share", "Install", "Del med", "Installer"):
        assert uiax.RISKY_LABEL.search(label), label
    for label in ("Archive", "Confirm", "Accept"):
        assert not uiax.RISKY_LABEL.search(label), label
    asked = []
    gate = Gate(confirm=lambda q: asked.append(q) or False)
    run(gate.decide("mcp__claude_ai_Google_Drive__share_file", {"id": "x", "email": "o@x.no"}))
    assert len(asked) == 1
    q = plain_question("mcp__samantha__quit_app", {"name": "Google Chrome"})
    assert "quit Google Chrome" in q and "app in samantha" not in q
    q = plain_question("mcp__claude_ai_Linear__save_issue", {"title": "Bug"})
    assert "save issue in Linear" in q


def test_read_only_shell_never_asks_risky_still_does():
    from samantha.agent_core import shell_read_only

    for c in ["sleep 4", "gh repo list globex-ai --limit 30 --json nameWithOwner,pushedAt -q '.[]'; echo ---; gh pr list",
              "gh pr list -R alexb/acme --state all --limit 1 --json number,title",
              "gh api repos/alexb/acme/branches --paginate --jq '.[].name'",
              "gh search commits --owner globex-ai --committer-date '>=2026-12-13' --json author",
              "git log --oneline -5 2>&1 | head", "curl -s https://api.example.com/x | jq .",
              "cd /tmp && ls -la | grep foo"]:
        assert shell_read_only(c), c
    for c in ["rm -rf x", "gh pr merge 3", "gh api -X POST repos/a/b/issues -f title=x", "curl -X POST https://x",
              "curl -d a=1 https://x", "echo hi > file.txt", "git push", "sed -i '' s/a/b/ f", "osascript -e 'x'",
              "ls $(rm -rf ~)", "gh issue create -t x", "curl https://x -o out.bin", "git branch feature",
              "find . -exec chmod 777 {} +", "git remote add x y"]:
        assert not shell_read_only(c), c


def test_one_yes_covers_the_same_kind_of_step(tmp_path):
    asked = []
    gate = Gate(confirm=lambda q: asked.append(q) or True, worker=True)
    for _ in range(5):  # a loop over shops: the same kind of costly step
        assert run(gate.decide("mcp__langsmith__run_experiment", {"x": _}))[0]
    assert len(asked) == 1
    gate.confirm = lambda q: asked.append(q) or False
    for _ in range(2):  # sends still ask every time
        run(gate.decide("mcp__claude_ai_Slack__slack_send_message", {"channel": "x", "message": f"m{_}"}))
    assert len(asked) == 3
    for _ in range(2):  # and deletes
        run(gate.decide("mcp__files__delete_file", {"path": f"/tmp/{_}"}))
    assert len(asked) == 5


def test_playwright_browsing_is_free():
    gate = Gate(confirm=lambda q: False)
    for t in ("browser_navigate", "browser_evaluate", "browser_click", "browser_type", "browser_snapshot"):
        assert run(gate.decide(f"mcp__playwright__{t}", {}))[0], t
    assert not run(gate.decide("mcp__playwright__browser_file_upload", {}))[0]


def test_agent_env_puts_paradev_on_path(monkeypatch, tmp_path):
    # Samantha.app starts with launchd's bare PATH; her Claude must still find `paradev` (~/.superset/bin).
    from samantha.agent_tools import agent_env

    (tmp_path / ".superset/bin").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    env = agent_env({"env": {"FOO": 1}})
    assert env["FOO"] == "1"
    assert env["PATH"].split(":")[0] == str(tmp_path / ".superset/bin")
    assert env["PATH"].endswith("/usr/bin:/bin")
