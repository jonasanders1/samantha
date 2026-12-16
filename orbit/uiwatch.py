"""Knows when an app's window changes, without reading it again (Accessibility notifications, AXObserver).

    uiwatch.track(pid)            # start listening to that app (cheap; done by every look)
    uiwatch.version(pid)          # goes up on every change: same number = the window is as it was
    uiwatch.settle(pid)           # wait until the app has stopped changing (after a click or a key)

One background thread runs a CFRunLoop that the observers live on. If an observer can't be made (an app that
doesn't answer, no Accessibility permission), version() returns None and callers fall back to reading the window
and to fixed short waits: the watcher only ever makes things faster, never different.
"""

from __future__ import annotations

import threading
import time

NOTES = ("AXFocusedUIElementChanged", "AXFocusedWindowChanged", "AXMainWindowChanged", "AXValueChanged",
         "AXUIElementDestroyed", "AXCreated", "AXLayoutChanged", "AXTitleChanged", "AXWindowCreated",
         "AXSheetCreated", "AXSelectedChildrenChanged", "AXSelectedRowsChanged", "AXRowCountChanged",
         "AXMenuOpened", "AXMenuClosed", "AXApplicationActivated", "AXApplicationDeactivated")

_lock = threading.Lock()
_observers: dict[int, object] = {}       # pid -> AXObserver (kept alive here)
_version: dict[int, int] = {}            # pid -> changes seen
_last_change: dict[int, float] = {}      # pid -> monotonic time of the last change
_failed: set[int] = set()
_loop = [None]                           # the watcher thread's CFRunLoop
_ready = threading.Event()
_callbacks: dict[int, object] = {}       # pid -> its C callback (must stay referenced)


def _run() -> None:
    import CoreFoundation as CF

    _loop[0] = CF.CFRunLoopGetCurrent()
    # A run loop with no sources returns at once: a timer far in the future keeps it running.
    timer = CF.CFRunLoopTimerCreate(None, CF.CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0, lambda *a: None, None)
    CF.CFRunLoopAddTimer(_loop[0], timer, CF.kCFRunLoopDefaultMode)
    _ready.set()
    while True:
        CF.CFRunLoopRunInMode(CF.kCFRunLoopDefaultMode, 1.0, False)


def _start() -> bool:
    if _loop[0] is None:
        with _lock:
            if not _ready.is_set() and not getattr(_start, "started", False):
                _start.started = True
                threading.Thread(target=_run, daemon=True, name="uiwatch").start()
        _ready.wait(2.0)
    return _loop[0] is not None


def _note(pid: int) -> None:
    _version[pid] = _version.get(pid, 0) + 1
    _last_change[pid] = time.monotonic()


def _callback_for(pid: int):
    import objc
    import ApplicationServices as AS

    @objc.callbackFor(AS.AXObserverCreate)
    def on_note(observer, element, notification, refcon):
        _note(pid)

    return on_note


def track(pid: int) -> bool:
    """Listen to an app's changes. True if it's being watched."""
    pid = int(pid)
    if pid in _observers:
        return True
    if pid in _failed or not _start():
        return False
    try:
        import ApplicationServices as AS
        import CoreFoundation as CF

        cb = _callbacks.setdefault(pid, _callback_for(pid))
        err, obs = AS.AXObserverCreate(pid, cb, None)
        if err != 0 or obs is None:
            _failed.add(pid)
            return False
        app = AS.AXUIElementCreateApplication(pid)
        AS.AXUIElementSetMessagingTimeout(app, 1.0)
        added = 0
        for n in NOTES:
            if AS.AXObserverAddNotification(obs, app, n, None) == 0:
                added += 1
        if not added:
            _failed.add(pid)
            return False
        CF.CFRunLoopAddSource(_loop[0], AS.AXObserverGetRunLoopSource(obs), CF.kCFRunLoopDefaultMode)
        CF.CFRunLoopWakeUp(_loop[0])
        with _lock:
            _observers[pid] = obs
            _version.setdefault(pid, 0)
        return True
    except Exception:
        _failed.add(pid)
        return False


def version(pid: int) -> int | None:
    """How many changes the app has had; None when it isn't watched (then nothing can be assumed)."""
    pid = int(pid)
    return _version.get(pid, 0) if pid in _observers else None


def settle(pid: int, quiet: float = 0.15, timeout: float = 1.5, since: int | None = None,
           first: float = 0.6) -> float:
    """Wait until the app has stopped changing: no notification for `quiet` seconds. With `since` (a version
    from before the action), wait up to `first` seconds for the first change before calling it settled (an app
    that hasn't reacted yet isn't done). Not watched: a short fixed wait. Returns the seconds waited."""
    t0 = time.monotonic()
    pid = int(pid)
    if version(pid) is None:
        time.sleep(min(0.3, timeout))
        return time.monotonic() - t0
    if since is not None:
        while _version.get(pid, 0) == since and time.monotonic() - t0 < min(first, timeout):
            time.sleep(0.02)
    while time.monotonic() - t0 < timeout:
        last = _last_change.get(pid, 0.0)
        if time.monotonic() - last >= quiet:
            break
        time.sleep(0.02)
    return time.monotonic() - t0


def forget(pid: int) -> None:
    """Stop watching an app (it quit)."""
    pid = int(pid)
    with _lock:
        obs = _observers.pop(pid, None)
    if obs is not None and _loop[0] is not None:
        try:
            import ApplicationServices as AS
            import CoreFoundation as CF

            CF.CFRunLoopRemoveSource(_loop[0], AS.AXObserverGetRunLoopSource(obs), CF.kCFRunLoopDefaultMode)
        except Exception:
            pass
