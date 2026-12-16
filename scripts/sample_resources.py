"""Sample Samantha's CPU and memory once a minute into logs/resources.csv (all her processes together).

Used to compare the Python UI with the Swift UI. Run in the background:
    .venv/bin/python scripts/sample_resources.py python &
The argument labels the rows (python or swift). CPU is the share of one core over the last minute.
Rows split the brain process from the rest, so moving drawing out of it shows up.
"""
from __future__ import annotations

import csv
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samantha import config as config_mod  # noqa: E402

APP = "/Applications/Samantha.app/Contents/MacOS/Samantha"
FIELDS = ["time", "ui", "processes", "cpu_total_pct", "cpu_brain_pct", "cpu_ui_pct", "rss_total_mb", "rss_brain_mb",
          "rss_ui_mb"]


def cputime(s: str) -> float:
    """ps TIME like 3:45.82 or 1:02:03.40 -> seconds."""
    parts = [float(p) for p in s.replace("-", ":").split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def snapshot() -> dict[int, tuple[int, int, float, str]]:
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss=,time=,command="], capture_output=True, text=True).stdout
    procs = {}
    for line in out.splitlines():
        f = line.split(None, 4)
        if len(f) == 5:
            procs[int(f[0])] = (int(f[1]), int(f[2]), cputime(f[3]), f[4])
    return procs


def tree(procs) -> tuple[int | None, int | None, list[int]]:
    """(app pid, brain pid, all pids) for the running Samantha.app."""
    root = next((p for p, v in procs.items() if v[3].endswith(APP)), None)
    if root is None:
        return None, None, []
    pids, todo = [root], [root]
    while todo:
        cur = todo.pop()
        kids = [p for p, v in procs.items() if v[0] == cur]
        pids += kids
        todo += kids
    brain = next((p for p in pids if "samantha.menubar" in procs[p][3] or "samantha.core" in procs[p][3]), None)
    return root, brain, pids


def main() -> None:
    label = sys.argv[1] if len(sys.argv) > 1 else "python"
    path = config_mod.logs_dir() / "resources.csv"
    if not path.exists():
        with path.open("w", newline="") as f:
            csv.writer(f).writerow(FIELDS)
    prev, prev_t = {}, time.monotonic()
    while True:
        procs = snapshot()
        now = time.monotonic()
        root, brain, pids = tree(procs)
        if root is not None and prev:
            dt = now - prev_t

            def cpu(ps):
                return sum(procs[p][2] - prev.get(p, procs[p][2]) for p in ps) / dt * 100

            def rss(ps):
                return sum(procs[p][1] for p in ps) / 1024

            ui = [root] if brain != root else []  # Swift UI = the app process itself; today it's the C launcher
            row = [time.strftime("%Y-%m-%dT%H:%M:%S"), label, len(pids), round(cpu(pids), 1),
                   round(cpu([brain] if brain else []), 1), round(cpu(ui), 1), round(rss(pids)),
                   round(rss([brain] if brain else [])), round(rss(ui))]
            with path.open("a", newline="") as f:
                csv.writer(f).writerow(row)
        prev, prev_t = {p: procs[p][2] for p in pids}, now
        time.sleep(60)


if __name__ == "__main__":
    main()
