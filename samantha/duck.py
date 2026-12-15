"""Optional: turn the Mac's output down while Samantha listens to you, and back to exactly where it was after.

General on purpose (any app: music, video, calls, games): it changes the system output volume, not one player.
Only when the Mac is actually playing something, and it never touches a volume you changed in the meantime.
Off by default (stt.duck_while_listening); echo cancelling is the main fix.
"""

from __future__ import annotations

import subprocess
import threading


def _osa(script: str) -> str:
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def get_volume() -> int | None:
    v = _osa("output volume of (get volume settings)")
    return int(v) if v.isdigit() else None


def set_volume(v: int) -> None:
    _osa(f"set volume output volume {max(0, min(100, int(v)))}")


class Ducker:
    def __init__(self, level: float = 0.3, playing=None, get=get_volume, set_=set_volume):
        self.level = level            # fraction of the current volume while listening
        self.playing = playing or (lambda: True)
        self._get, self._set = get, set_
        self._saved: int | None = None
        self._ducked_to: int | None = None
        self._lock = threading.Lock()

    def listening(self, on: bool) -> None:
        with self._lock:
            if on and self._saved is None:
                if not self.playing():
                    return
                v = self._get()
                if not v:
                    return
                self._saved, self._ducked_to = v, max(1, round(v * self.level))
                self._set(self._ducked_to)
            elif not on and self._saved is not None:
                if self._get() == self._ducked_to:  # leave it alone if the user changed the volume meanwhile
                    self._set(self._saved)
                self._saved = self._ducked_to = None
