"""Orbit watches the Paradev agents it hands coding work to and says their real result when they stop
(orbit/handoffs.py, TaskManager's "waiting" state). A fake Paradev: nothing real is started, read or spoken."""

import asyncio
import json
import threading
import time

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from orbit import handoffs
from orbit.handoffs import BACKGROUND, Watch, Watcher, handoffs_in, last_assistant
from orbit.tasks import TaskManager

HOST, WS, TERM = "host-vm", "ws-1", "term-1"
CREATE_CMD = (f"paradev ws create --host {HOST} --project p1 --name 'Camera view' --branch orbit/camera "
              f"--agent claude --prompt 'Build the live camera view' --json")
CREATE_OUT = {"workspace": {"id": WS, "hostId": HOST, "name": "Camera view", "branch": "orbit/camera"},
              "terminals": [], "agents": [{"ok": True, "kind": "terminal", "sessionId": TERM, "label": "Claude"}]}
RESULT = "The live camera view is ready on orbit/camera. All 212 tests pass.\n\n- new CameraView\n- docs updated"


# -- fakes ----------------------------------------------------------------------------------------------
class Agent:
    def __init__(self, state="starting", at=0.0, message=""):
        self.state, self.at, self.message, self.background, self.fail = state, at, message, False, 0


class FakeParadev:
    """What `paradev agents explain / wait / read` and `terminals read` would say, per terminal id."""

    def __init__(self):
        self.agents: dict[str, Agent] = {}
        self.calls = 0

    def agent(self, aid=TERM) -> Agent:
        return self.agents.setdefault(aid, Agent())

    def finish(self, message, aid=TERM, state="idle"):
        a = self.agent(aid)
        a.message, a.state, a.at = message, state, time.time()

    async def state(self, w):
        self.calls += 1
        a = self.agent(w.agent)
        if a.fail:
            a.fail -= 1
            raise handoffs.ParadevError("host is offline")
        return {"state": a.state, "at": a.at * 1000 if a.at else None}

    async def wait(self, w, until, timeout):
        await asyncio.sleep(0.02)

    async def last_message(self, w):
        return self.agent(w.agent).message

    async def background(self, w):
        return self.agent(w.agent).background

    async def name(self, w):
        return "Camera view"


class Recorder:
    def __init__(self):
        self.news, self.notes = [], []

    def announce(self, text):
        self.news.append(text)

    def notify(self, title, text):
        self.notes.append((title, text))

    def ask(self, q, timeout=5):
        return False


def result(text):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                         session_id="sess-1", total_cost_usd=0.01, result=text)


class FakeClient:
    def __init__(self, script, delay=0.0):
        self.script, self.delay, self.prompts, self._queue = script, delay, [], []

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def query(self, prompt):
        self.prompts.append(prompt)
        self._queue = list(self.script(prompt))

    async def receive_response(self):
        while self._queue:
            await asyncio.sleep(self.delay)
            msg = self._queue.pop(0)
            if callable(msg):  # a step that happens mid-turn (a tool call finishing)
                r = msg()
                if asyncio.iscoroutine(r):
                    await r
                continue
            yield msg
            if isinstance(msg, ResultMessage):
                return


@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    threading.Thread(target=lp.run_forever, daemon=True).start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


def fast(w: Watcher) -> Watcher:
    w.settle_s, w.poll_s, w.max_backoff_s = 0.01, 0.02, 0.05
    return w


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def make(loop, tmp_path, turns, paradev=None, delay=0.02):
    """A TaskManager whose worker plays `turns` (one list per turn: messages and callables(m, gate))."""
    conv, paradev = Recorder(), paradev or FakeParadev()
    gates, clients, it = [], [], iter(turns)

    def factory(opts):
        def script(prompt):
            return [(lambda s=s: s(m, gates[-1])) if callable(s) else s for s in next(it)]
        c = FakeClient(script, delay)
        clients.append(c)
        return c

    m = TaskManager({"max_tasks": 1, "task_update_s": 0, "task_keep_alive_s": 0}, loop, conv,
                    options_factory=lambda gate, resume: gates.append(gate), client_factory=factory,
                    log_dir=tmp_path / "logs", probe=paradev)
    fast(m.handoffs)
    return m, conv, paradev, clients


def created(m, gate):
    """The worker's `paradev ws create --agent` call finishing (what the PostToolUse hook passes on)."""
    m.handoffs.observe(gate, "Bash", {"command": CREATE_CMD}, {"stdout": json.dumps(CREATE_OUT), "stderr": ""})


def said(text):
    return [AssistantMessage(content=[TextBlock(text)], model="m"), result(text)]


HANDOFF = [AssistantMessage(content=[ToolUseBlock(id="1", name="Bash", input={"command": CREATE_CMD})], model="m"),
           created, *said("Handed off to a Claude agent in Camera view on the dev VM.")]


# -- (a) not done while its agent works, then its real result ------------------------------------------
def test_task_waits_for_its_agent_then_says_the_agents_result(loop, tmp_path):
    m, conv, paradev, _ = make(loop, tmp_path, [HANDOFF])
    paradev.agent().state = "working"
    m.start("Camera view", "build the live camera view", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    time.sleep(0.2)
    assert conv.news == ["Started Camera view.", "Camera view is handed off. I'll tell you when it's ready."]
    assert not any("is done" in n or "is ready" in n for n in conv.news)
    assert m.running() == []  # waiting doesn't hold a worker slot (max_tasks is 1 here)
    assert "still working" in m.list()
    paradev.finish(RESULT)
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    assert conv.news[-1] == ("Camera view is ready. The live camera view is ready on orbit/camera. "
                             "All 212 tests pass. The details are on screen.")
    assert conv.notes[-1][1] == RESULT
    assert RESULT in m.status("camera view")  # "what did it say" has the whole message
    assert m.handoffs.watches == {}


# -- (b) a worker that left a background wait behind and quit -------------------------------------------
def test_worker_that_quit_after_a_background_wait_is_still_reported(loop, tmp_path):
    bg = AssistantMessage(content=[ToolUseBlock(id="2", name="Bash", input={
        "command": f"paradev agents wait --host {HOST} --workspace {WS} --terminal {TERM} --until settled",
        "run_in_background": True})], model="m")
    turn = HANDOFF[:2] + [bg, *said("I'm checking on it in the background and will report when it's done.")]
    m, conv, paradev, _ = make(loop, tmp_path, [turn])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    assert not any("is done" in n for n in conv.news)
    paradev.finish(RESULT)
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    assert sum("is ready" in n for n in conv.news) == 1


# -- (c) the agent needs input or approval, or died -----------------------------------------------------
def test_agent_question_is_said_as_needing_input(loop, tmp_path):
    m, conv, paradev, _ = make(loop, tmp_path, [HANDOFF])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    paradev.finish("The camera view works on the VM. Should it also show the microphone level?")
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    assert conv.news[-1].startswith("Camera view needs your input.")
    assert "Should it also show the microphone level?" in conv.news[-1]


def test_agent_waiting_for_approval_and_dead_terminal(loop):
    conv, paradev = Recorder(), FakeParadev()
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev))
    paradev.agent("t-a").state = "working"
    paradev.agent("t-b").state = "working"
    w.arm(HOST, WS, "t-a", name="Billing fix")
    w.arm(HOST, WS, "t-b", name="Docs pass")
    paradev.finish("I need to run a migration.", aid="t-a", state="blocked")
    paradev.finish("", aid="t-b", state="exited")
    assert wait_for(lambda: len(conv.news) == 2)
    assert "Billing fix is waiting for your approval in Paradev." in conv.news
    assert any(n.startswith("Docs pass stopped: its agent exited.") for n in conv.news)
    time.sleep(0.2)
    assert len(conv.news) == 2  # the approval is asked once, and it is still watched
    paradev.agent("t-a").state = "working"  # the owner approved it in Paradev
    time.sleep(0.1)
    paradev.finish("Ran the migration. Billing is fixed.", aid="t-a")
    assert wait_for(lambda: conv.news[-1] == "Billing fix is ready. Ran the migration. Billing is fixed.")
    assert len(conv.news) == 3


# -- (d) a follow-up re-arms the watch: one new announcement ---------------------------------------------
def test_follow_up_to_the_agent_rearms_and_says_the_new_answer_once(loop, tmp_path):
    m, conv, paradev, _ = make(loop, tmp_path, [HANDOFF])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    paradev.finish(RESULT)
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    n = len(conv.news)
    paradev.agent().state = "working"
    sent = {"command": f"paradev terminals send --host {HOST} --workspace {WS} --terminal {TERM} "
                       "--text 'Add a mute button too' --json"}
    guard = type("G", (), {"task": None})()
    m.handoffs.observe(guard, "Bash", sent, {"stdout": '{"submitted": true}'})
    time.sleep(0.2)
    assert len(conv.news) == n  # still working on the follow-up
    paradev.finish("Added the mute button. Tests pass.")
    assert wait_for(lambda: len(conv.news) == n + 1)
    time.sleep(0.2)
    assert conv.news[n:] == ["Camera view is ready. Added the mute button. Tests pass."]
    assert "Added the mute button" in m.status("camera view")


# -- (e) a restart carries on with saved watches, and says once what finished meanwhile ------------------
def test_restart_resumes_a_saved_watch_and_says_it_once(loop, tmp_path):
    path = tmp_path / "handoffs.json"
    conv, paradev = Recorder(), FakeParadev()
    first = fast(Watcher(loop, conv, path, probe=paradev))
    paradev.agent().state = "working"
    first.arm(HOST, WS, TERM, name="Camera view")
    assert wait_for(lambda: paradev.calls > 0)
    first.close()  # Orbit quits; the agent finishes while it is off
    assert json.loads(path.read_text())["watches"][0]["status"] == "watching"
    paradev.finish(RESULT)
    conv2 = Recorder()
    second = fast(Watcher(loop, conv2, path, probe=paradev))
    second.resume()
    assert wait_for(lambda: conv2.news)
    assert conv2.news[0].startswith("Camera view is ready. The live camera view is ready")
    conv3 = Recorder()
    fast(Watcher(loop, conv3, path, probe=paradev)).resume()
    time.sleep(0.3)
    assert conv3.news == []


def test_restart_finishes_a_waiting_task(loop, tmp_path):
    m, conv, paradev, _ = make(loop, tmp_path, [HANDOFF])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    m.handoffs.close()
    paradev.finish(RESULT)
    m2, conv2, _, _ = make(loop, tmp_path, [], paradev=paradev)
    assert m2.tasks["camera view"].status in ("waiting", "done")
    assert wait_for(lambda: m2.tasks["camera view"].status == "done")
    assert [n for n in conv2.news if "ready" in n] == [
        "Camera view is ready. The live camera view is ready on orbit/camera. All 212 tests pass. "
        "The details are on screen."]


# -- (f) the worker waited itself: the result is said once ------------------------------------------------
def test_agent_done_before_the_worker_ends_is_said_once(loop, tmp_path):
    async def agent_finishes(m, gate):  # the worker waits for its agent itself (blocking agents wait)
        paradev.finish(RESULT)
        for _ in range(250):
            if m.handoffs.for_task(gate.task.uid)[0].status == "settled":
                break
            await asyncio.sleep(0.02)

    paradev = FakeParadev()
    paradev.agent().state = "working"
    turn = HANDOFF[:2] + [agent_finishes, *said("Camera view is done: the agent finished and all tests pass.")]
    m, conv, _, _ = make(loop, tmp_path, [turn], paradev=paradev)
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    time.sleep(0.3)
    assert conv.news == ["Started Camera view.", "Camera view is ready. The live camera view is ready on "
                         "orbit/camera. All 212 tests pass. The details are on screen."]


def test_worker_steps_after_the_agent_run_when_it_is_done(loop, tmp_path):
    turn = HANDOFF[:2] + list(said("Handed off to the agent.\nAfter the agent: open its pull request and "
                                   "send the link to the owner's notes."))
    m, conv, paradev, clients = make(loop, tmp_path, [turn, said("Opened the pull request and noted the link.")])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    paradev.finish(RESULT)
    assert wait_for(lambda: m.tasks["camera view"].status == "done")
    assert "open its pull request" in clients[-1].prompts[-1] and RESULT in clients[-1].prompts[-1]
    assert conv.news[-1] == "Camera view is done. Opened the pull request and noted the link."
    assert not any("is ready" in n for n in conv.news)


# -- (g) "settled" straight away, because the agent hasn't taken the prompt up yet ------------------------
def test_agent_idle_from_before_the_prompt_is_not_taken_as_done(loop):
    conv, paradev = Recorder(), FakeParadev()
    old = paradev.agent()
    old.state, old.at, old.message = "idle", time.time() - 60, "Earlier answer."
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev))
    w.arm(HOST, WS, TERM, name="Camera view")
    time.sleep(0.3)
    assert conv.news == [] and w.watches[f"{HOST}/{WS}/{TERM}"].status == "watching"
    old.state = "working"
    time.sleep(0.1)
    paradev.finish("New answer.")
    assert wait_for(lambda: conv.news)
    assert conv.news == ["Camera view is ready. New answer."]


def test_quick_turn_finished_between_looks_counts(loop):
    """It took the prompt up and finished before the first look: its last event is newer than the send."""
    conv, paradev = Recorder(), FakeParadev()
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev))
    sent = time.time()
    paradev.finish("Done in a second.")
    w.arm(HOST, WS, TERM, name="Quick one", armed_at=sent)
    assert wait_for(lambda: conv.news == ["Quick one is ready. Done in a second."])


def test_waiting_on_its_own_background_work_is_not_done(loop):
    conv, paradev = Recorder(), FakeParadev()
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev))
    paradev.agent().state = "working"
    w.arm(HOST, WS, TERM, name="Camera view")
    paradev.agent().background = True
    paradev.finish("Waiting on the test run.")
    time.sleep(0.3)
    assert conv.news == [] and "background" in w.watches[f"{HOST}/{WS}/{TERM}"].note
    paradev.agent().background = False
    paradev.finish("All tests pass, the camera view is done.")
    assert wait_for(lambda: conv.news == ["Camera view is ready. All tests pass, the camera view is done."])


def test_paradev_errors_are_retried(loop):
    conv, paradev, lines = Recorder(), FakeParadev(), []
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev, log=lines.append))
    paradev.agent().fail = 3
    paradev.agent().state = "working"
    w.arm(HOST, WS, TERM, name="Camera view")
    paradev.finish("Done.")
    assert wait_for(lambda: conv.news == ["Camera view is ready. Done."])
    assert sum("offline" in x for x in lines) == 3


def test_cancel_stops_waiting(loop, tmp_path):
    m, conv, paradev, _ = make(loop, tmp_path, [HANDOFF])
    paradev.agent().state = "working"
    m.start("Camera view", "x", kind="coding")
    assert wait_for(lambda: m.tasks["camera view"].status == "waiting")
    assert m.cancel("camera view").startswith("Stopped waiting for Camera view.")
    paradev.finish(RESULT)
    time.sleep(0.3)
    assert not any("is ready" in n for n in conv.news) and m.handoffs.watches == {}


# -- reading handoffs from tool calls -----------------------------------------------------------------
def test_handoffs_are_read_from_paradev_cli_and_mcp_calls():
    got = handoffs_in("Bash", {"command": "cd /x && " + CREATE_CMD + " | tee out.json"},
                      {"stdout": "Creating...\n" + json.dumps(CREATE_OUT)})
    assert got == [{"host": HOST, "workspace": WS, "agent": TERM, "kind": "terminal", "name": "Camera view"}]
    no_agent = CREATE_CMD.replace("--agent claude --prompt 'Build the live camera view' ", "")
    assert handoffs_in("Bash", {"command": no_agent}, {"stdout": json.dumps({**CREATE_OUT, "agents": []})}) == []
    send = handoffs_in("Bash", {"command": f"~/.superset/bin/paradev terminals send --local --workspace {WS} "
                                           f"--terminal {TERM} --text \"also do X\""}, {"stdout": "{}"})
    assert send == [{"host": "local", "workspace": WS, "agent": TERM, "kind": "terminal", "name": ""}]
    staged = f"paradev terminals send --workspace {WS} --terminal {TERM} --text 'x' --no-submit"
    assert handoffs_in("Bash", {"command": staged}, {}) == []
    agent = handoffs_in("Bash", {"command": f"paradev agents create --host {HOST} --workspace {WS} --agent claude "
                                            "--prompt go --json"},
                        {"stdout": json.dumps({"ok": True, "kind": "terminal", "sessionId": "t-9"})})
    assert agent[0]["agent"] == "t-9" and agent[0]["host"] == HOST
    chat = handoffs_in("Bash", {"command": f"paradev sessions send --host {HOST} --workspace {WS} --session s-1 "
                                           "--prompt more"}, {"stdout": "{}"})
    assert chat[0]["kind"] == "chat" and chat[0]["agent"] == "s-1"
    mcp = handoffs_in("mcp__plugin_paradev_paradev__workspaces_create",
                      {"hostId": HOST, "projectId": "p1", "name": "Camera view", "agents": [{"agent": "claude"}]},
                      [{"type": "text", "text": json.dumps(CREATE_OUT)}])
    assert mcp == [{"host": HOST, "workspace": WS, "agent": TERM, "kind": "terminal", "name": "Camera view"}]
    msend = handoffs_in("mcp__superset__terminals_send", {"hostId": HOST, "workspaceId": WS, "terminalId": TERM,
                                                          "text": "go on"}, "ok")
    assert msend[0]["agent"] == TERM
    assert handoffs_in("Bash", {"command": "paradev snapshot --json"}, {"stdout": "{}"}) == []
    assert handoffs_in("mcp__plugin_paradev_paradev__terminals_read", {"terminalId": TERM}, "x") == []


def test_hook_arms_with_the_time_the_call_was_let_through(loop):
    conv, paradev = Recorder(), FakeParadev()
    w = fast(Watcher(loop, conv, path=_tmp_file(), probe=paradev))
    paradev.agent().state = "working"
    handoffs.CURRENT[0] = w
    try:
        gate = type("G", (), {"task": None, "allowed_at": {"tu-1": 1234.5}})()
        hook = handoffs.post_tool_hook(gate)
        out = asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": CREATE_CMD},
                                "tool_response": {"stdout": json.dumps(CREATE_OUT)}}, "tu-1", None))
        assert out == {} and gate.allowed_at == {}
        assert w.watches[f"{HOST}/{WS}/{TERM}"].armed_at == 1234.5
    finally:
        handoffs.CURRENT[0] = None
        w.close()


def test_last_message_and_background_from_real_shaped_output():
    text = ("User: Do it\n\nAssistant: Working on it.\n\nUser: <task-notification>\n<status>completed</status>\n"
            "</task-notification>\n\nAssistant: Finished. Tests pass.\n\nUser: thanks? no reply yet")
    assert last_assistant(text) == "Finished. Tests pass."
    assert BACKGROUND.search("✻ Churned for 2s · done 10:54 PM · 1 shell still running")
    assert BACKGROUND.search("✻ Waiting for 1 background agent to finish")
    assert BACKGROUND.search("  ⏵⏵ bypass permissions on · 2 shells · ↓ to manage")
    assert not BACKGROUND.search("✻ Brewed for 50s · done 10:56 PM\n  ⏵⏵ bypass permissions on · /tasks to see subagents")


def _tmp_file():
    import tempfile
    from pathlib import Path

    return Path(tempfile.mkdtemp(prefix="orbit-test-handoffs-")) / "handoffs.json"


def test_watch_roundtrips_through_its_file(tmp_path):
    w = Watch(host=HOST, workspace=WS, agent=TERM, name="Camera view", task="abc")
    assert Watch(**json.loads(json.dumps(handoffs.asdict(w)))) == w
