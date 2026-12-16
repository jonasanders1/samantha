"""One worker at a time on the mouse and keyboard (samantha.acting), and she stays free while they wait."""
import asyncio
import subprocess
import sys
import threading
import time

import pytest

from samantha import acting, uiax


@pytest.fixture(autouse=True)
def own_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_ACTING_LOCK", str(tmp_path / "acting.lock"))
    monkeypatch.setattr(acting, "POLL_S", 0.01)


def test_two_threads_take_turns_never_at_the_same_time():
    inside, overlaps, order = [0], [], []

    def worker(name):
        with acting.acting(name, wait_s=5):
            inside[0] += 1
            overlaps.append(inside[0])
            order.append(name)
            time.sleep(0.05)
            inside[0] -= 1

    ts = [threading.Thread(target=worker, args=(f"Task {n}",)) for n in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert max(overlaps) == 1 and len(order) == 4


def test_a_waiting_worker_is_told_once_and_gets_it_when_released():
    told, got = [], []
    release = threading.Event()

    def holder():
        with acting.acting("Task Mail", wait_s=1):
            release.wait(2)

    h = threading.Thread(target=holder)
    h.start()
    time.sleep(0.05)

    def waiter():
        with acting.acting("Task Slack", wait_s=3, on_wait=told.append) as waited:
            got.append(waited)

    w = threading.Thread(target=waiter)
    w.start()
    time.sleep(0.1)
    assert acting.status() == "Task Mail is using the screen; Task Slack is waiting for it."
    release.set()
    h.join()
    w.join()
    assert len(told) == 1 and told[0].startswith(acting.WAITING) and "Task Mail" in told[0]
    assert got and got[0] > 0
    assert acting.status() == ""


def test_busy_after_the_wait_with_who_holds_it():
    release = threading.Event()

    def hold():
        with acting.acting("Task Mail", wait_s=1):
            release.wait(2)

    h = threading.Thread(target=hold)
    h.start()
    time.sleep(0.05)
    with pytest.raises(acting.Busy) as e:
        with acting.acting("", wait_s=0.1):
            pytest.fail("ran while another worker held the screen")
    assert e.value.holder == "Task Mail" and "Task Mail is using the screen" in str(e.value)
    release.set()
    h.join()


def test_the_same_thread_may_take_it_again():
    with acting.acting("Task A", wait_s=0.1):
        with acting.acting("Task A", wait_s=0.1):
            pass
        assert acting.holder() == "Task A"
    assert acting.holder() == ""


def test_esc_stops_a_wait(monkeypatch):
    release = threading.Event()

    def hold():
        with acting.acting("Task A", wait_s=1):
            release.wait(2)

    h = threading.Thread(target=hold)
    h.start()
    time.sleep(0.05)

    def stopped():
        raise uiax.Stopped(uiax.STOPPED)

    with pytest.raises(uiax.Stopped):
        with acting.acting("Task B", wait_s=5, abort=stopped):
            pass
    release.set()
    h.join()


HOLD = """
import sys, time
from samantha import acting
with acting.acting("Task Other process", wait_s=1):
    print("held", flush=True)
    time.sleep(float(sys.argv[1]))
"""


def _other_process(seconds):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_another_process_holding_it_counts_too():
    p = _other_process(30)
    try:
        assert acting.holder() == "Task Other process"
        with pytest.raises(acting.Busy):
            with acting.acting("Task Here", wait_s=0.1):
                pass
    finally:
        p.kill()
        p.wait()


def test_a_crashed_process_lets_go_at_once():
    p = _other_process(30)
    p.kill()  # no clean exit, no finally
    p.wait()
    with acting.acting("Task Here", wait_s=0.5) as waited:
        assert waited < 0.5
    assert acting.holder() == ""


def test_guard_stays_free_while_one_task_acts_and_another_waits(monkeypatch):
    """A task holds the screen, a second task's ui_ step waits in its own thread: the guard's loop keeps
    answering, task tracking reads fine, and the guard's own UI step gives up fast instead of hanging."""
    from samantha.agent_tools import ui_tools

    monkeypatch.setattr(uiax, "scroll", lambda d="down", n=5, i=None, app_name=None: "Scrolled.")
    release = threading.Event()

    def task_a():
        with acting.acting("Task A", wait_s=1):
            release.wait(5)

    holder = threading.Thread(target=task_a)
    holder.start()
    time.sleep(0.05)
    tool_b = {t.name: t for t in ui_tools(who="Task B")}["ui_scroll"]
    tool_guard = {t.name: t for t in ui_tools(who="", wait_s=0.2)}["ui_scroll"]

    async def main():
        waiting = asyncio.create_task(tool_b.handler({"direction": "down"}))
        ticks = 0
        start = time.monotonic()
        while time.monotonic() - start < 0.3:  # the loop stays responsive while Task B waits
            await asyncio.sleep(0.01)
            ticks += 1
        assert ticks > 10
        assert "Task B is waiting" in acting.status()
        guard = await asyncio.wait_for(tool_guard.handler({"direction": "down"}), timeout=2)
        assert "Task A is using the screen" in guard["content"][0]["text"]
        assert not waiting.done()
        release.set()
        b = await asyncio.wait_for(waiting, timeout=3)
        return b["content"][0]["text"]

    text = asyncio.run(main())
    holder.join()
    assert "Scrolled." in text and "another task was using the screen" in text


def test_task_list_says_who_has_the_screen():
    from samantha.tasks import _screen_status

    with acting.acting("Task Mail", wait_s=1):
        assert _screen_status() == "Task Mail is using the screen."
