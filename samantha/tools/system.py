"""System: volume, dark mode, battery, time and date, timers."""

from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Callable

from . import macos
from .macos import ActionError, applescript_str
from .registry import tool


@tool(
    "Set the Mac's output volume from 0 to 100. Example: 'set volume to 30'. Use 0 to mute.",
    {"level": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Volume 0-100"}},
)
def set_volume(level: int) -> str:
    macos.osascript(f"set volume output volume {int(level)} without output muted")
    return f"Volume set to {int(level)}."


@tool(
    "Switch dark mode on, off, or toggle it. Example: 'turn on dark mode'.",
    {"mode": {"type": "string", "enum": ["on", "off", "toggle"], "description": "on, off or toggle"}},
    required=[],
)
def toggle_dark_mode(mode: str = "toggle") -> str:
    value = {"on": "true", "off": "false", "toggle": "not dark mode"}[mode]
    macos.osascript(
        "tell application \"System Events\" to tell appearance preferences "
        f"to set dark mode to {value}"
    )
    if macos.DRY_RUN:
        return "Dark mode changed."
    now = macos.osascript(
        'tell application "System Events" to tell appearance preferences to get dark mode'
    )
    return "Dark mode is now on." if now == "true" else "Dark mode is now off."


@tool("Get the current time and today's date (not calendar events). Example: 'what time is it'.", {})
def get_time_or_date() -> str:
    now = datetime.now()
    return now.strftime("It is %H:%M on %A, %B %-d, %Y.")


@tool("Get the battery level and whether it is charging. Example: 'how much battery is left'.", {})
def get_battery() -> str:
    out = macos.run(["pmset", "-g", "batt"])
    if macos.DRY_RUN:
        return "Battery is at 80 percent."
    m = re.search(r"(\d+)%;\s*([\w ]+?);\s*([\d:]+ remaining|\(no estimate\)|[^;\n]*)", out)
    if not m:
        raise ActionError("Couldn't read the battery status")
    pct, state, remaining = m.groups()
    return f"Battery is at {pct} percent, {state.strip()}, {remaining.strip()}."


# The main loop sets this so a finished timer can be spoken aloud.
on_timer_done: Callable[[str], None] | None = None
_timers: list[threading.Timer] = []


def _timer_fired(label: str) -> None:
    text = f"Your {label} timer is done." if label else "Your timer is done."
    try:
        macos.osascript(
            f"display notification {applescript_str(text)} with title \"Samantha\" sound name \"Glass\""
        )
    except ActionError:
        pass
    if on_timer_done:
        on_timer_done(text)


_NOT_A_LABEL = re.compile(
    r"\b(a|an|the|my|for|timer|countdown|\d+(\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"fifteen|twenty|thirty|forty|fifty|sixty|half|an?|hours?|hrs?|minutes?|mins?|seconds?|secs?)\b",
    re.I,
)


def _clean_label(label: str) -> str:
    """Drop labels that only repeat the duration, e.g. '5 minutes' or 'timer'."""
    label = (label or "").strip().strip(".")
    return label if _NOT_A_LABEL.sub("", label).strip(" -,.") else ""


@tool(
    "Start a countdown timer. Example: 'set a timer for 10 minutes for the pasta'.",
    {
        "minutes": {"type": "number", "minimum": 0.1, "maximum": 1440, "description": "Length in minutes"},
        "label": {"type": "string", "description": "Optional name, e.g. pasta"},
    },
    required=["minutes"],
)
def set_timer(minutes: float, label: str = "") -> str:
    label = _clean_label(label)
    t = threading.Timer(minutes * 60, _timer_fired, args=(label,))
    t.daemon = True
    if not macos.DRY_RUN:
        t.start()
        _timers.append(t)
    if minutes < 1:
        span = f"{round(minutes * 60)} seconds"
    elif minutes == int(minutes):
        span = f"{int(minutes)} minute" + ("s" if minutes != 1 else "")
    else:
        span = f"{minutes:g} minutes"
    return f"Timer set for {span}" + (f" for {label}." if label else ".")


@tool("Cancel all running countdown timers. Example: 'cancel the timer', 'never mind the timer'.", {})
def cancel_timer() -> str:
    running = [t for t in _timers if t.is_alive()]
    for t in running:
        t.cancel()
    _timers.clear()
    if not running:
        return "No timers are running."
    return "Timer cancelled." if len(running) == 1 else f"Cancelled {len(running)} timers."
