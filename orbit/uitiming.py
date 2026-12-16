"""How fast the screen follows the brain: one row per UI update in logs/ui_latency.csv.

wait_ms is from the moment the brain asked for the update to the moment the UI started on it (the queue),
run_ms is how long the UI took to apply it. Used to compare the Python UI with the Swift UI on real use.
Rows are buffered and written at most every few seconds, so logging costs next to nothing.
"""
from __future__ import annotations

import csv
import threading
import time

from . import config as config_mod

FIELDS = ["time", "ui", "event", "wait_ms", "run_ms", "total_ms"]
_rows: list[list] = []
_lock = threading.Lock()
_last_flush = [0.0]
IMPL = ["python"]


def _path():
    return config_mod.logs_dir() / "ui_latency.csv"


def record(event: str, asked: float, started: float, ended: float) -> None:
    """Times from time.perf_counter() (asked/started/ended)."""
    row = [time.strftime("%Y-%m-%dT%H:%M:%S"), IMPL[0], event, round((started - asked) * 1000, 2),
           round((ended - started) * 1000, 2), round((ended - asked) * 1000, 2)]
    with _lock:
        _rows.append(row)
    if time.monotonic() - _last_flush[0] > 5:
        flush()


def flush() -> None:
    with _lock:
        rows, _rows[:] = list(_rows), []
        _last_flush[0] = time.monotonic()
    if not rows:
        return
    try:
        p = _path()
        new = not p.exists()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(FIELDS)
            w.writerows(rows)
    except OSError as e:
        print(f"[uitiming] {e!r}", flush=True)


def live_event(state) -> str:
    """Name a live-window update by what changed: listening, partial (words appearing), thinking, sentence..."""
    mode = getattr(state, "mode", "")
    if mode == "listening" and getattr(state, "you", ""):
        return "live:partial"
    if mode == "responding":
        return "live:sentence"
    return f"live:{mode}"


def record_wall(event: str, asked: float, started: float, ended: float, ui: str = "swift") -> None:
    """Same row from wall-clock times (time.time() here, Date() in Swift: the same clock)."""
    row = [time.strftime("%Y-%m-%dT%H:%M:%S"), ui, event, round((started - asked) * 1000, 2),
           round((ended - started) * 1000, 2), round((ended - asked) * 1000, 2)]
    with _lock:
        _rows.append(row)
    if time.monotonic() - _last_flush[0] > 5:
        flush()
