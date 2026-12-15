"""What Samantha knows about right now: a small Mac snapshot sent with each request, memory, and rules."""

from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime
from pathlib import Path


from . import hidden, profile  # noqa: E402

MEMORY = profile.user_file("memory.md")
RULES = profile.user_file("rules.md")  # rules added by voice: the owner's, so not in CLAUDE.md
BROWSERS = {"Safari": "URL of front document", "Google Chrome": "URL of active tab of front window",
            "Arc": "URL of active tab of front window", "Brave Browser": "URL of active tab of front window"}


def _osa(script: str, timeout: float = 1.5) -> str:
    try:
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def frontmost_app() -> str:
    try:
        from AppKit import NSWorkspace  # pyobjc, comes with rumps

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.localizedName()) if app else ""
    except Exception:
        return ""


def browser_url(app: str) -> str:
    if app not in BROWSERS:
        return ""
    prop = BROWSERS[app]
    return _osa(f'tell application "{app}" to get {prop}') + " | " + _osa(
        f'tell application "{app}" to get name of {"front document" if app == "Safari" else "active tab of front window"}')


def clipboard(limit: int = 200) -> str:
    try:
        out = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=1).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = re.sub(r"\s+", " ", out).strip()
    return out[:limit] + ("…" if len(out) > limit else "")


def now_playing() -> str:
    try:
        from . import spotify

        return spotify.client().now_playing()
    except Exception:
        return ""


_POOL = None


def snapshot(cfg: dict | None = None, budget_s: float = 0.6) -> str:
    """About 200 tokens: time, frontmost app, browser page, clipboard, music. Parts that take longer than
    budget_s (a slow browser, the Spotify API) are left out rather than delaying the answer."""
    global _POOL
    from concurrent.futures import ThreadPoolExecutor, wait

    cfg = cfg or {}
    _POOL = _POOL or ThreadPoolExecutor(4, thread_name_prefix="context")
    app = frontmost_app()
    jobs = {}
    if app and cfg.get("browser_url", True) and app in BROWSERS:
        jobs["Browser page"] = _POOL.submit(browser_url, app)
    if cfg.get("clipboard", True):
        jobs["Clipboard"] = _POOL.submit(clipboard)
    if cfg.get("music", True):
        jobs["Spotify"] = _POOL.submit(now_playing)
    wait(list(jobs.values()), timeout=budget_s)
    lines = [f"Time: {datetime.now().strftime('%A %d %B %Y, %H:%M')}"]
    if app:
        lines.append(f"Frontmost app: {app}")
    for label, fut in jobs.items():
        value = fut.result() if fut.done() and not fut.exception() else ""
        value = value.strip(" |")
        value = hidden.hide_clipboard(value) if label == "Clipboard" else hidden.hide(value)
        if value and not value.startswith("Nothing"):
            lines.append(f"{label}: {value[:200]}")
    return "\n".join(lines)


def screenshot(path: Path | None = None) -> str:
    """Capture the main screen (needs Screen Recording permission for Samantha). Returns the path.

    Saved as a JPEG scaled to the screen's size in points, so a pixel in the image is a point on screen (what
    ui_click_xy takes) and the image stays small (~150 KB instead of a 2x Retina PNG)."""
    stamp = int(time.time() * 1000)
    raw = Path("/tmp") / f"samantha-screen-{stamp}.png"
    path = path or Path("/tmp") / f"samantha-screen-{stamp}.jpg"
    out = subprocess.run(["screencapture", "-x", "-C", "-t", "png", str(raw)], capture_output=True, text=True)
    if out.returncode != 0 or not raw.exists() or raw.stat().st_size == 0:
        raise RuntimeError("macOS didn't allow a screenshot. Allow Samantha under System Settings > "
                           "Privacy & Security > Screen & System Audio Recording.")
    try:
        from AppKit import NSScreen

        width = int(NSScreen.mainScreen().frame().size.width)
        r = subprocess.run(["sips", "--resampleWidth", str(width), "-s", "format", "jpeg",
                            "-s", "formatOptions", "70", str(raw), "--out", str(path)], capture_output=True)
        if r.returncode == 0 and path.exists():
            raw.unlink(missing_ok=True)
            return str(path)
    except Exception:
        pass
    return str(raw)


def remember(fact: str) -> str:
    fact = re.sub(r"\s+", " ", fact).strip()
    if not fact:
        return "Nothing to remember."
    MEMORY.parent.mkdir(parents=True, exist_ok=True)
    with MEMORY.open("a") as f:
        f.write(f"- {fact} ({datetime.now():%Y-%m-%d})\n")
    return f"Remembered: {fact}"


def add_rule(rule: str) -> str:
    rule = re.sub(r"\s+", " ", rule).strip()
    if not rule:
        return "No rule given."
    from .routing import LOCKED

    if LOCKED.search(rule):
        return ("Not added: rules can't change asking before sending, deleting, paying, submitting or signing in, "
                "the sign-off line, or typing passwords.")
    RULES.parent.mkdir(parents=True, exist_ok=True)
    text = RULES.read_text() if RULES.exists() else "# Rules added by voice\n"
    RULES.write_text(text.rstrip() + f"\n- {rule}\n")
    return f"Added the rule: {rule}. It applies from the next request."
