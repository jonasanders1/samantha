"""The pipe between Samantha's brain (this Python process) and her native Swift UI (Samantha.app itself).

Samantha.app starts Python with one end of a socket pair on the fd named by SAMANTHA_UI_FD. Messages are one JSON
object per line, both ways, each with a "t" (type). Sending is safe from any thread and never waits for the UI:
there is no queue or timer in between, so an update reaches the screen as soon as the brain has it.

Brain -> UI:  state, level, live, type_box, ask, ask_hide, info, tasks, menu, pill, guide, companion, marker...
UI -> brain:  hello, typed, typing, live_click, answer, menu_click, menu_open, ...
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from typing import Callable

_sock: list[socket.socket | None] = [None]
_lock = threading.Lock()
_handlers: dict[str, list[Callable[[dict], None]]] = {}
_on = [False]


def available() -> bool:
    """Started by the Swift Samantha.app (it handed us a pipe)."""
    return bool(os.environ.get("SAMANTHA_UI_FD"))


def active() -> bool:
    """The Swift UI is drawing (connected and switched on)."""
    return _on[0]


def connect() -> bool:
    fd = os.environ.get("SAMANTHA_UI_FD")
    if not fd or _sock[0] is not None:
        return _sock[0] is not None
    try:
        s = socket.socket(fileno=int(fd))
    except OSError as e:
        print(f"[ui] no pipe to the Swift UI: {e!r}", flush=True)
        return False
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
    _sock[0] = s
    threading.Thread(target=_read, args=(s,), name="ui-bridge", daemon=True).start()
    return True


def start(engine: str) -> bool:
    """Tell Samantha.app which UI draws: "swift" (it shows its windows) or "python" (it stays invisible)."""
    if not connect():
        return False
    _on[0] = engine == "swift"
    send({"t": "hello", "ui": engine, "pid": os.getpid()})
    return _on[0]


def send(msg: dict) -> None:
    s = _sock[0]
    if s is None:
        return
    msg.setdefault("at", time.time())  # when the brain asked: the UI logs how long it took to draw
    data = (json.dumps(msg, separators=(",", ":"), ensure_ascii=False, default=str) + "\n").encode()
    try:
        with _lock:
            s.sendall(data)
    except OSError as e:
        print(f"[ui] send failed: {e!r}", flush=True)


def on(kind: str, fn: Callable[[dict], None]) -> None:
    _handlers.setdefault(kind, []).append(fn)


def _read(s: socket.socket) -> None:
    buf = b""
    while True:
        try:
            chunk = s.recv(65536)
        except OSError:
            return
        if not chunk:
            print("[ui] the Swift UI closed the pipe", flush=True)
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            for fn in _handlers.get(msg.get("t", ""), []):
                try:
                    fn(msg)
                except Exception as e:  # noqa: BLE001
                    print(f"[ui] handler {msg.get('t')}: {e!r}", flush=True)
