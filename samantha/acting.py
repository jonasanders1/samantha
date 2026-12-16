"""One worker at a time on the mouse and keyboard.

Samantha runs many background tasks at once, and she stays free to talk while they work. Only driving the Mac's
UI is one at a time: two tasks clicking and typing into the same screen fight over it. Every ui_ step that sends
input (click, type, key, menu, scroll, draw, click_xy, fill, set, focus, a ui_do run) and every instant command
holds this lock while it acts. Reading a window (ui_look), opening an app and everything that isn't UI (MCP
tools, the shell, the web, task tracking, the guard's answers, the voice loop) never touches it.

The lock is flock on a file in Samantha's run folder, so it also covers separate processes, and it belongs to the
open file: a worker that crashes or is killed lets go at once. Inside one process each thread opens the file on its
own, so two threads exclude each other like two processes do; a thread that already holds it may take it again
(nested steps). A worker that finds it taken waits a little in its own thread (never on the guard's or the voice
loop's), with a clear message, then gives up with Busy.

After Freefall's src/freefall/safety/acting.py (https://github.com/walidboulanouar/freefall, MIT License,
Copyright (c) 2026 Freefall contributors), with a short wait instead of refusing at once.
"""

from __future__ import annotations

import fcntl
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

FILE_NAME = "acting.lock"
WORKER_WAIT_S = 120.0     # a background task waits this long for the screen
QUICK_WAIT_S = 5.0        # the guard and instant commands: she must stay free to talk
POLL_S = 0.1
WAITING = "Another task is using the screen; waiting"

_local = threading.local()             # .depth: how many times this thread holds it
_mu = threading.Lock()
_holder: list = [""]                   # who holds it in this process ("" = nobody here)
_waiting: dict[int, str] = {}          # thread id -> who is waiting in this process


class Busy(RuntimeError):
    """The screen stayed taken by another worker for the whole wait."""

    def __init__(self, holder: str, waited: float):
        self.holder, self.waited = holder, waited
        who = holder or "Another task"
        super().__init__(f"{who} is using the screen and still was after {waited:.0f} s, so I didn't do this step. "
                         "Try again in a moment, or do something that doesn't need the screen first.")


def lock_path() -> Path:
    env = os.environ.get("SAMANTHA_ACTING_LOCK")
    if env:
        return Path(env).expanduser()
    from . import profile

    return profile.path("run") / FILE_NAME


def holder() -> str:
    """Who holds the screen now: this process's worker, else what the holding process wrote in the file."""
    if _holder[0]:
        return _holder[0]
    try:
        fd = os.open(lock_path(), os.O_RDWR)
    except OSError:
        return ""
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return os.pread(fd, 200, 0).decode("utf-8", "replace").strip() or "Another task"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return ""
    finally:
        os.close(fd)


def status() -> str:
    """One line for task lists: who uses the screen and who waits for it ("" when nobody)."""
    with _mu:
        waiting = sorted(set(_waiting.values()))
    h = holder()
    parts = []
    if h:
        parts.append(f"{h} is using the screen")
    if waiting:
        parts.append(", ".join(w or "a step" for w in waiting) + (" is" if len(waiting) == 1 else " are")
                     + " waiting for it")
    return "; ".join(parts) + "." if parts else ""


@contextmanager
def acting(who: str = "", wait_s: float = WORKER_WAIT_S, on_wait: Callable[[str], None] | None = None,
           abort: Callable[[], None] | None = None) -> Iterator[float]:
    """Hold the screen for the block; yields how long it waited. Waits up to wait_s for another worker (on_wait is
    told once, with who holds it), calling abort() between tries (it may raise, e.g. uiax.Stopped on Esc). Busy if
    it stays taken."""
    depth = getattr(_local, "depth", 0)
    if depth:  # this thread holds it already
        _local.depth = depth + 1
        try:
            yield 0.0
        finally:
            _local.depth -= 1
        return
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    start = time.monotonic()
    told = False
    me = threading.get_ident()
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
            with _mu:
                _waiting[me] = who
            if not told:
                told = True
                h = holder()
                msg = f"{WAITING}" + (f" ({h})." if h else ".")
                print(f"[ui] {who or 'a step'}: {msg}", flush=True)
                if on_wait:
                    on_wait(msg)
            if abort:
                abort()
            if time.monotonic() - start >= wait_s:
                raise Busy(holder(), time.monotonic() - start)
            time.sleep(POLL_S)
        with _mu:
            _waiting.pop(me, None)
            _holder[0] = who or "A task"
        try:
            os.ftruncate(fd, 0)
            os.pwrite(fd, (who or "A task").encode("utf-8")[:200], 0)
        except OSError:
            pass
        _local.depth = 1
        try:
            yield time.monotonic() - start
        finally:
            _local.depth = 0
            with _mu:
                _holder[0] = ""
            try:
                os.ftruncate(fd, 0)
            except OSError:
                pass
    finally:
        with _mu:
            _waiting.pop(me, None)
        os.close(fd)  # closing releases the flock
