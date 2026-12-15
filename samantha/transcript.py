"""logs/transcript.log: just the conversation (what was heard and what Samantha said), for `tail -f`.

The detailed log (timings, tools, errors) stays in logs/samantha.log."""
from __future__ import annotations

import threading
import time
from pathlib import Path

_path: Path | None = None
_lock = threading.Lock()


def setup(path: str | Path | None) -> None:
    global _path
    _path = Path(path) if path else None
    if _path:
        _path.parent.mkdir(parents=True, exist_ok=True)


def _write(line: str, gap: bool = False) -> None:
    if not _path:
        return
    from . import hidden

    line = hidden.hide(line)  # secrets stay out of the log file too
    stamp = time.strftime("%H:%M:%S")
    with _lock, open(_path, "a", encoding="utf-8") as f:  # opened per line: always flushed, survives rotation
        f.write(("\n" if gap else "") + f"{stamp}  {line}\n")


def you(text: str) -> None:
    if text and text.strip():
        _write(f"You: {text.strip()}", gap=True)  # a blank line starts each exchange


def samantha(text: str) -> None:
    if text and text.strip():
        _write(f"Samantha: {text.strip()}")


def note(text: str) -> None:
    if text and text.strip():
        _write(f"({text.strip()})")
