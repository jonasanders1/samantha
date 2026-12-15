"""Samantha's personality: agent/soul.md (static, part of the cached system prompt) and a mode
(playful | balanced | serious) sent as one short line with each request, so changing it never breaks the
prompt cache. Off unless agent.soul is true in config.yaml."""
from __future__ import annotations

import re
from pathlib import Path

MODES = ("playful", "balanced", "serious")
SOUL_PATH = Path(__file__).resolve().parents[1] / "agent" / "soul.md"
_STATE = {"mode": None}

SPOKEN = [  # whole request only, so "be serious about the budget" still goes to the guard
    (re.compile(r"^(ok(ay)?,? )?(be|get|go) (more )?(serious|professional)( now)?( please)?[.!]?$|^serious mode[.!]?$", re.I), "serious"),
    (re.compile(r"^(ok(ay)?,? )?(have (some )?fun|be (more )?(fun|funny|playful)|lighten up|loosen up)( now)?( please)?[.!]?$|^(fun|playful) mode[.!]?$", re.I), "playful"),
    (re.compile(r"^(ok(ay)?,? )?(back to )?normal( mode)?( please)?[.!]?$|^(be )?(yourself|balanced)( again)?[.!]?$", re.I), "balanced"),
]
SAID = {"serious": "Okay, serious mode.", "playful": "Oh, we're having fun now.", "balanced": "Back to normal."}


def enabled(acfg: dict) -> bool:
    return bool(acfg.get("soul", False))


def text() -> str:
    try:
        body = SOUL_PATH.read_text()
    except OSError:
        return ""
    return "\n".join(line for line in body.splitlines() if not line.startswith("Edit freely")).strip()


def mode(acfg: dict) -> str:
    m = _STATE["mode"] or str(acfg.get("personality", "balanced")).lower()
    return m if m in MODES else "balanced"


def set_mode(acfg: dict, m: str, save=None) -> None:
    """Sticks until changed. save(m) persists it (config.yaml), e.g. from the menu."""
    _STATE["mode"] = m
    acfg["personality"] = m
    if save:
        save(m)


def spoken_mode(request: str) -> str | None:
    t = request.strip().strip("\"'")
    t = re.sub(r"^(hey |ok(ay)? )?samantha[,.!]?\s*", "", t, flags=re.I)
    for pat, m in SPOKEN:
        if pat.match(t):
            return m
    return None


def mode_line(acfg: dict) -> str:
    return f"<personality>{mode(acfg)}</personality>"
