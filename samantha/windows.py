"""Samantha tidies the screen: lists the windows on it, lays them out side by side, in rows, a grid or one big
window with the rest stacked beside it (no overlap, an even gap), places one window ("left half", "right
third", "the other screen"), and puts everything back as it was. Windows move through Accessibility (the
same permission the ui_ tools use), so nothing needs to come to the front except to show the result.

Coordinates are Accessibility's: points from the top left of the main display. NSScreen counts from the
bottom left; screens() converts.
"""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field

GAP = 10            # points between windows and around the edge
MIN_W, MIN_H = 120, 80
SKIP_APPS = {"Samantha", "samantha-capture", "Dock", "Window Server", "Control Centre", "Control Center",
             "Notification Centre", "Notification Center", "Spotlight"}


@dataclass
class Screen:
    n: int
    name: str
    x: float
    y: float
    w: float
    h: float
    main: bool = False

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.w, self.h


@dataclass
class Win:
    n: int
    app: str
    pid: int
    title: str
    el: object
    x: float
    y: float
    w: float
    h: float
    fullscreen: bool = False
    minimized: bool = False
    screen: int = 1
    extra: dict = field(default_factory=dict)

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.w, self.h

    def name(self) -> str:
        t = self.title if len(self.title) <= 60 else self.title[:59] + "…"
        return f"{self.app}" + (f' "{t}"' if t else "")


# -- layout math (no Mac calls: tested on its own) --------------------------------------------------------------
Rect = tuple[float, float, float, float]

LAYOUTS = ("auto", "columns", "rows", "grid", "main", "full", "center", "cascade")
ALIASES = {"side by side": "columns", "side-by-side": "columns", "sidebyside": "columns", "vertical": "columns",
           "split": "columns", "halves": "columns", "horizontal": "rows", "stacked": "rows", "stack": "rows",
           "tile": "auto", "tiles": "grid", "quarters": "grid", "focus": "main", "main and side": "main",
           "master": "main", "maximize": "full", "maximise": "full", "fill": "full", "fullscreen": "full",
           "centre": "center", "nice": "auto", "tidy": "auto"}


def layout_name(s: str) -> str:
    s = (s or "auto").strip().lower().replace("_", " ")
    s = ALIASES.get(s, s)
    if s not in LAYOUTS:
        raise ValueError(f"Unknown layout {s!r}: use one of {', '.join(LAYOUTS)}.")
    return s


def _cells(x: float, y: float, w: float, h: float, cols: int, rows: int, gap: float) -> list[Rect]:
    cw, ch = (w - gap * (cols - 1)) / cols, (h - gap * (rows - 1)) / rows
    return [(x + c * (cw + gap), y + r * (ch + gap), cw, ch) for r in range(rows) for c in range(cols)]


def layout_rects(layout: str, n: int, area: Rect, gap: float = GAP, ratio: float = 0.6) -> list[Rect]:
    """n non-overlapping frames on `area` (a screen's visible frame), in the order the windows were given."""
    if n <= 0:
        return []
    layout = layout_name(layout)
    if layout == "auto":
        layout = "full" if n == 1 else "columns" if n == 2 else "main" if n == 3 else "grid"
    ax, ay, aw, ah = area
    x, y, w, h = ax + gap, ay + gap, aw - 2 * gap, ah - 2 * gap
    if layout == "full":
        return [(x, y, w, h)] * n
    if layout == "center":
        cw, ch = min(w, max(aw * 0.62, 900)), min(h, ah * 0.82)
        return [(ax + (aw - cw) / 2, ay + (ah - ch) / 2, cw, ch)] * n
    if layout == "cascade":  # the one layout that overlaps on purpose: each a step down and right
        step = 28
        cw, ch = w * 0.7, h * 0.75
        return [(x + (i % 8) * step, y + (i % 8) * step, cw, ch) for i in range(n)]
    if layout == "columns":
        return _cells(x, y, w, h, n, 1, gap)
    if layout == "rows":
        return _cells(x, y, w, h, 1, n, gap)
    if layout == "main":
        if n == 1:
            return [(x, y, w, h)]
        ratio = min(max(ratio, 0.3), 0.8)
        mw = (w - gap) * ratio
        return [(x, y, mw, h)] + _cells(x + mw + gap, y, w - mw - gap, h, 1, n - 1, gap)
    # grid: as square as the screen allows; a short last row spreads its windows over the full width
    cols = max(1, math.ceil(math.sqrt(n * w / h / 1.6)))
    cols = min(cols, n)
    rows = math.ceil(n / cols)
    rh = (h - gap * (rows - 1)) / rows
    out: list[Rect] = []
    for r in range(rows):
        k = min(cols, n - r * cols)
        out += _cells(x, y + r * (rh + gap), w, rh, k, 1, gap)
    return out


_FRACTIONS = {"half": 1 / 2, "halves": 1 / 2, "third": 1 / 3, "thirds": 1 / 3, "quarter": 1 / 4, "fourth": 1 / 4,
              "two thirds": 2 / 3, "two-thirds": 2 / 3, "three quarters": 3 / 4}


def place_fraction(where) -> tuple[float, float, float, float]:
    """A spoken place as fractions (x, y, w, h) of a screen: "left half", "right third", "top left", "center",
    "full", "left two thirds", "middle third", "bottom half", or [x, y, w, h] fractions given directly."""
    if isinstance(where, (list, tuple)) and len(where) == 4:
        return tuple(float(v) for v in where)  # type: ignore[return-value]
    s = re.sub(r"\s+", " ", str(where or "").lower().replace("-", " ")).strip()
    s = re.sub(r"\b(of the screen|of screen|the|side|part|corner)\b", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in ("", "full", "fill", "maximize", "maximise", "whole screen", "all", "full screen", "fullscreen"):
        return 0, 0, 1, 1
    if s in ("center", "centre", "middle"):
        return 0.19, 0.09, 0.62, 0.82
    frac = None
    for k in sorted(_FRACTIONS, key=len, reverse=True):
        if k in s:
            frac = _FRACTIONS[k]
            s = s.replace(k, " ").strip()
            break
    words = set(s.split())
    left, right = "left" in words, "right" in words
    top, bottom = bool(words & {"top", "upper"}), bool(words & {"bottom", "lower"})
    middle = bool(words & {"middle", "center", "centre"})
    if (left or right) and (top or bottom):  # a corner: a quarter unless a size was named
        f = frac or 0.5
        return (0 if left else 1 - f), (0 if top else 0.5), f, 0.5
    if left or right or (middle and not (top or bottom) and frac):
        f = frac or 0.5
        if middle:
            return (1 - f) / 2, 0, f, 1
        return (0 if left else 1 - f), 0, f, 1
    if top or bottom:
        f = frac or 0.5
        return 0, (0 if top else 1 - f), 1, f
    raise ValueError(f"I don't know the place {where!r}: say left/right/top/bottom half or third, a corner, "
                     "center or full.")


def fraction_rect(frac, area: Rect, gap: float = GAP) -> Rect:
    """Fractions of a screen's visible frame -> a frame in points, with the gap kept at the edges and between
    neighbours (two halves leave exactly one gap between them)."""
    fx, fy, fw, fh = frac
    ax, ay, aw, ah = area
    x0, y0 = ax + aw * fx, ay + ah * fy
    x1, y1 = ax + aw * (fx + fw), ay + ah * (fy + fh)
    x0 += gap if fx <= 0.001 else gap / 2
    y0 += gap if fy <= 0.001 else gap / 2
    x1 -= gap if fx + fw >= 0.999 else gap / 2
    y1 -= gap if fy + fh >= 0.999 else gap / 2
    return x0, y0, max(MIN_W, x1 - x0), max(MIN_H, y1 - y0)


def overlaps(a: Rect, b: Rect) -> bool:
    return a[0] < b[0] + b[2] - 1 and b[0] < a[0] + a[2] - 1 and a[1] < b[1] + b[3] - 1 and b[1] < a[1] + a[3] - 1


APP_ALIAS = {"chrome": "google chrome", "vs code": "code", "vscode": "code", "teams": "microsoft teams",
             "outlook": "microsoft outlook", "word": "microsoft word", "excel": "microsoft excel",
             "powerpoint": "microsoft powerpoint", "terminal": "terminal", "claude": "claude"}


def pick(wins: list[Win], specs: list) -> tuple[list[Win], list[str]]:
    """The windows the user named, in that order. A spec is a number from list_windows, an app name or part of
    a window title; the frontmost matching window not picked yet wins, so "Chrome, Chrome" is two Chrome
    windows. "all <app>" takes every window of that app."""
    out: list[Win] = []
    missing: list[str] = []
    for spec in specs:
        s = str(spec).strip()
        if not s:
            continue
        if s.isdigit():
            hit = [w for w in wins if w.n == int(s)]
        else:
            every = s.lower().startswith("all ")
            q = s[4:].strip().lower() if every else s.lower()
            q = APP_ALIAS.get(q, q)
            free = [w for w in wins if w not in out]
            hit = [w for w in free if w.app.lower() == q] or [w for w in free if w.app.lower().startswith(q)] \
                or [w for w in free if q in w.app.lower()] or [w for w in free if q in w.title.lower()]
            if not every:
                hit = hit[:1]
        hit = [w for w in hit if w not in out]
        if hit:
            out += hit
        else:
            missing.append(s)
    return out, missing


# -- the Mac ----------------------------------------------------------------------------------------------------
def _ax():
    import ApplicationServices as AS

    return AS


def _attr(el, name: str):
    err, val = _ax().AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def _set(el, name: str, value) -> bool:
    return _ax().AXUIElementSetAttributeValue(el, name, value) == 0


def _frame(el) -> Rect | None:
    AS = _ax()
    pos, size = _attr(el, "AXPosition"), _attr(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
    ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    return (float(p.x), float(p.y), float(s.width), float(s.height)) if ok1 and ok2 else None


def _set_frame(el, r: Rect) -> None:
    import Quartz as Q

    AS = _ax()
    x, y, w, h = (round(v) for v in r)
    size = AS.AXValueCreate(AS.kAXValueCGSizeType, Q.CGSizeMake(w, h))
    pos = AS.AXValueCreate(AS.kAXValueCGPointType, Q.CGPointMake(x, y))
    # Size first (a big window can't move where it doesn't fit), then where, then size again (an app may clamp
    # the size to the screen it was on before the move).
    _set(el, "AXSize", size)
    _set(el, "AXPosition", pos)
    _set(el, "AXSize", size)


def move_to(el, x: float, y: float) -> None:
    """Only where a window sits (the hand drag): no resize."""
    import Quartz as Q

    AS = _ax()
    _set(el, "AXPosition", AS.AXValueCreate(AS.kAXValueCGPointType, Q.CGPointMake(round(x), round(y))))


def screens() -> list[Screen]:
    """Each display's usable area (without the menu bar and Dock) in Accessibility points, main display first."""
    from AppKit import NSScreen

    all_ = list(NSScreen.screens() or [])
    if not all_:
        return [Screen(1, "Screen", 0, 25, 1440, 875, True)]
    top = all_[0].frame().size.height  # the main display's height: flips bottom-left y to top-left y
    out = []
    for i, s in enumerate(all_, 1):
        v = s.visibleFrame()
        name = str(s.localizedName()) if hasattr(s, "localizedName") else f"Screen {i}"
        out.append(Screen(i, name, float(v.origin.x), float(top - v.origin.y - v.size.height),
                          float(v.size.width), float(v.size.height), i == 1))
    return out


def screen_of(r: Rect, scr: list[Screen]) -> Screen:
    """The screen holding most of r (its centre as a tie-break)."""
    def area(s: Screen) -> float:
        w = min(r[0] + r[2], s.x + s.w) - max(r[0], s.x)
        h = min(r[1] + r[3], s.y + s.h) - max(r[1], s.y)
        return max(0.0, w) * max(0.0, h)
    best = max(scr, key=area)
    if area(best) > 0:
        return best
    cx, cy = r[0] + r[2] / 2, r[1] + r[3] / 2
    return min(scr, key=lambda s: abs(s.x + s.w / 2 - cx) + abs(s.y + s.h / 2 - cy))


def find_screen(spec, scr: list[Screen], current: Screen | None = None) -> Screen:
    s = str(spec or "").strip().lower()
    if not s:
        return current or scr[0]
    if s.isdigit() and 1 <= int(s) <= len(scr):
        return scr[int(s) - 1]
    if s in ("main", "built-in", "builtin", "laptop", "primary"):
        if s in ("built-in", "builtin", "laptop"):
            for x in scr:
                if "built" in x.name.lower():
                    return x
        return scr[0]
    if s in ("other", "next", "external", "second") and len(scr) > 1:
        if s == "external":
            ext = [x for x in scr if "built" not in x.name.lower()]
            if ext:
                return ext[0]
        i = scr.index(current) if current in scr else 0
        return scr[(i + 1) % len(scr)]
    for x in scr:
        if s in x.name.lower():
            return x
    return current or scr[0]


def _onscreen() -> list[tuple[int, Rect]]:
    """(pid, frame) of normal windows on screen now, front to back (this Space only)."""
    import Quartz as Q

    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    out = []
    for w in info:
        if w.get("kCGWindowLayer", 0) != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        out.append((int(w.get("kCGWindowOwnerPID", 0)),
                    (float(b.get("X", 0)), float(b.get("Y", 0)), float(b.get("Width", 0)), float(b.get("Height", 0)))))
    return out


def _close(a: Rect, b: Rect, tol: float = 3) -> bool:
    return all(abs(p - q) <= tol for p, q in zip(a, b))


_last: list[list[Win]] = [[]]


def list_windows(include_minimized: bool = False) -> list[Win]:
    """The app windows on this screen now (this Space), front to back, numbered from 1. Hidden apps' windows and
    other Spaces don't count; minimized ones only when asked."""
    from AppKit import NSWorkspace

    order = _onscreen()
    scr = screens()
    me = os.getpid()
    found: list[tuple[float, Win]] = []
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.activationPolicy() != 0 or app.processIdentifier() == me:
            continue
        name = str(app.localizedName() or "")
        if not name or name in SKIP_APPS:
            continue
        pid = int(app.processIdentifier())
        if app.isHidden() and not include_minimized:
            continue
        el = _ax().AXUIElementCreateApplication(pid)
        _ax().AXUIElementSetMessagingTimeout(el, 1.0)
        for w in _attr(el, "AXWindows") or []:
            sub = _attr(w, "AXSubrole")
            if sub not in ("AXStandardWindow", None):
                continue
            r = _frame(w)
            if r is None or r[2] < MIN_W or r[3] < MIN_H:
                continue
            mini = bool(_attr(w, "AXMinimized"))
            full = bool(_attr(w, "AXFullScreen"))
            rank = next((i for i, (p, f) in enumerate(order) if p == pid and _close(f, r)), None)
            if rank is None and not full and not (mini and include_minimized):
                continue  # another Space, or not really shown
            win = Win(0, name, pid, str(_attr(w, "AXTitle") or ""), w, *r, fullscreen=full, minimized=mini,
                      screen=screen_of(r, scr).n)
            found.append((rank if rank is not None else 10_000 + len(found), win))
    wins = [w for _, w in sorted(found, key=lambda t: t[0])]
    for i, w in enumerate(wins, 1):
        w.n = i
    _last[0] = wins
    return wins


def _app_for(spec: str):
    """The running app a spec names (app name, or a word in one of its window titles anywhere, any Space)."""
    from AppKit import NSWorkspace

    q = str(spec).strip().lower()
    q = q[4:].strip() if q.startswith("all ") else q
    q = APP_ALIAS.get(q, q)
    apps = [a for a in NSWorkspace.sharedWorkspace().runningApplications()
            if a.activationPolicy() == 0 and a.localizedName() and str(a.localizedName()) not in SKIP_APPS
            and a.processIdentifier() != os.getpid()]
    for test in (lambda n: n == q, lambda n: n.startswith(q), lambda n: q in n):
        for a in apps:
            if test(str(a.localizedName()).lower()):
                return a
    try:  # a window title on another Space: the window list knows its owner
        import Quartz as Q

        for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionAll, Q.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 0) == 0 and q in str(w.get("kCGWindowName") or "").lower():
                pid = int(w.get("kCGWindowOwnerPID", 0))
                for a in apps:
                    if a.processIdentifier() == pid:
                        return a
    except Exception:
        pass
    return None


def _focused(pid: int):
    el = _ax().AXUIElementCreateApplication(pid)
    _ax().AXUIElementSetMessagingTimeout(el, 1.0)
    for a in ("AXFocusedWindow", "AXMainWindow"):
        w = _attr(el, a)
        if w is not None and _attr(w, "AXRole") == "AXWindow":
            return w
    return None


def summon(specs: list) -> list[str]:
    """Bring windows that live on another Space (a full-screen app, another desktop) here: activate their app,
    take its window out of full screen, unhide it. Returns the app names brought over. The user often keeps
    apps in full screen; side by side needs them on one desktop."""
    from AppKit import NSApplicationActivateIgnoringOtherApps

    brought = []
    for spec in specs:
        app = _app_for(spec)
        if app is None:
            continue
        if app.isHidden():
            app.unhide()
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        w = None
        for _ in range(20):  # the Space switch animates
            time.sleep(0.1)
            w = _focused(app.processIdentifier())
            if w is not None:
                break
        if w is None:
            continue
        if _attr(w, "AXMinimized"):
            _set(w, "AXMinimized", False)
            time.sleep(0.3)
        if _attr(w, "AXFullScreen"):
            _set(w, "AXFullScreen", False)
            for _ in range(30):
                time.sleep(0.1)
                if not _attr(w, "AXFullScreen"):
                    break
            time.sleep(0.6)
        brought.append(str(app.localizedName()))
    return brought


def describe(wins: list[Win] | None = None) -> str:
    wins = list_windows() if wins is None else wins
    scr = screens()
    lines = []
    for s in scr:
        lines.append(f"Screen {s.n}{' (main)' if s.main else ''}: {s.name}, {int(s.w)}x{int(s.h)} usable")
    if not wins:
        return "\n".join(lines + ["No app windows on this screen."])
    for w in wins:
        flags = ", full screen" if w.fullscreen else ", minimized" if w.minimized else ""
        lines.append(f"{w.n}. {w.name()} — {int(w.w)}x{int(w.h)} at {int(w.x)},{int(w.y)}, screen {w.screen}{flags}")
    over = [(a, b) for i, a in enumerate(wins) for b in wins[i + 1:]
            if not (a.minimized or b.minimized) and overlaps(a.rect, b.rect)]
    lines.append(f"{len(over)} overlapping pair(s)." if over else "Nothing overlaps.")
    return "\n".join(lines)


# Frames before each change, newest last, so "put them back" works.
_history: list[list[tuple[object, Rect, bool, bool, str]]] = []


def _remember(wins: list[Win]) -> None:
    _history.append([(w.el, w.rect, w.fullscreen, w.minimized, w.name()) for w in wins])
    del _history[:-10]


def _ready(w: Win) -> None:
    """Out of full screen and minimized, so it can be placed."""
    if w.fullscreen:
        _set(w.el, "AXFullScreen", False)
        for _ in range(30):  # the animation takes about a second
            time.sleep(0.1)
            if not _attr(w.el, "AXFullScreen"):
                break
        time.sleep(0.4)
    if w.minimized or _attr(w.el, "AXMinimized"):
        _set(w.el, "AXMinimized", False)
        time.sleep(0.3)


def _front(wins: list[Win]) -> None:
    """Show the arranged windows above the rest, the first one on top."""
    from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication

    for w in reversed(wins):
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(w.pid)
        if app is not None and app.isHidden():
            app.unhide()
        _ax().AXUIElementPerformAction(w.el, "AXRaise")
        if app is not None:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.05)


def _apply(pairs: list[tuple[Win, Rect]]) -> list[str]:
    """Set each frame; returns notes for windows that wouldn't take theirs (a minimum size, a fixed size)."""
    notes = []
    for w, r in pairs:
        _ready(w)
        _set_frame(w.el, r)
    time.sleep(0.15)
    for w, r in pairs:
        got = _frame(w.el)
        if got is None:
            continue
        if got[2] > r[2] + 4 or got[3] > r[3] + 4:
            notes.append(f"{w.name()} won't go smaller than {int(got[2])}x{int(got[3])}")
        elif not _close(got[:2], r[:2], 6):
            notes.append(f"{w.name()} stayed at {int(got[0])},{int(got[1])}")
    return notes


def _hide_others(keep: list[Win]) -> list[str]:
    from AppKit import NSWorkspace

    pids = {w.pid for w in keep}
    hidden = []
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.activationPolicy() != 0 or app.processIdentifier() in pids or app.processIdentifier() == os.getpid():
            continue
        name = str(app.localizedName() or "")
        if name in ("Finder",) or name in SKIP_APPS or app.isHidden():
            continue
        if app.hide():
            hidden.append(name)
    return hidden


def arrange(layout: str = "auto", windows: list | None = None, screen=None, gap: float = GAP,
            ratio: float = 0.6, others: str = "leave") -> str:
    """Lay out windows without overlap. windows: what to arrange, in order (numbers from list_windows, app
    names or title words); empty = every window on that screen. others: leave | hide (hide the apps that
    aren't in the layout) | minimize."""
    lay = layout_name(layout)
    wins = list_windows(include_minimized=bool(windows))
    if not wins and not windows:
        return "There are no app windows on this screen to arrange."
    scr = screens()
    missing: list[str] = []
    if windows:
        specs = [s for s in windows if str(s).strip()]
        chosen, missing = pick(wins, specs)
        away = missing + [c.app for c in chosen if c.fullscreen]  # on another Space, or full screen
        if away and summon(away):
            summon([c.app for c in chosen if not c.fullscreen][:1])  # back to the desktop they all came to
            wins = list_windows(include_minimized=True)
            chosen, missing = pick(wins, specs)
        if not chosen:
            return f"No open window matches {', '.join(missing)}. Open windows:\n" + describe(wins)
    else:
        target = find_screen(screen, scr, scr[0]) if screen else None
        chosen = [w for w in wins if not w.minimized and (target is None or w.screen == target.n)]
        if target is None:  # every window on the screen the front window is on
            first = chosen[0].screen if chosen else 1
            chosen = [w for w in chosen if w.screen == first]
    first_scr = next((s for s in scr if s.n == chosen[0].screen), scr[0])
    target = find_screen(screen, scr, first_scr)
    rects = layout_rects(lay, len(chosen), target.rect, gap, ratio)
    _remember(chosen)
    notes = _apply(list(zip(chosen, rects)))
    hid: list[str] = []
    others = (others or "leave").lower()
    if others.startswith("hide"):
        hid = _hide_others(chosen)
    elif others.startswith("mini"):
        for w in wins:
            if w not in chosen and not w.minimized:
                _set(w.el, "AXMinimized", True)
                hid.append(w.name())
    _front(chosen)
    what = {"columns": "side by side", "rows": "in rows", "grid": "in a grid", "main": "with the first one big",
            "full": "full size", "center": "centered", "cascade": "cascaded", "auto": "tiled"}[lay]
    out = f"Arranged {len(chosen)} window(s) {what} on {target.name}: " + "; ".join(w.name() for w in chosen) + "."
    if missing:
        out += f" Not found: {', '.join(missing)}."
    if hid:
        out += f" {'Hid' if others.startswith('hide') else 'Minimized'}: {', '.join(hid)}."
    if notes:
        out += " " + "; ".join(notes) + "."
    return out + ' "Put them back" restores the old places (ui_restore).'


def place(window, where="left half", screen=None, gap: float = GAP) -> str:
    """One window to a place on its screen (or another screen): "left half", "right third", "top left",
    "center", "full", fractions [x, y, w, h], or only screen="other" to send it to the other display."""
    wins = list_windows(include_minimized=True)
    spec = window if window not in (None, "") else (wins[0].n if wins else "")
    chosen, missing = pick(wins, [spec])
    if missing and summon(missing):
        wins = list_windows(include_minimized=True)
        chosen, missing = pick(wins, [spec])
    if not chosen:
        return f"No open window matches {window!r}. Open windows:\n" + describe(wins)
    w = chosen[0]
    scr = screens()
    cur = next((s for s in scr if s.n == w.screen), scr[0])
    target = find_screen(screen, scr, cur)
    if where in (None, "") and target is not cur:  # same relative place on the other screen
        frac = ((w.x - cur.x) / cur.w, (w.y - cur.y) / cur.h, w.w / cur.w, w.h / cur.h)
        frac = (max(0, min(frac[0], 1 - min(frac[2], 1))), max(0, min(frac[1], 1 - min(frac[3], 1))),
                min(frac[2], 1), min(frac[3], 1))
        r = (target.x + frac[0] * target.w, target.y + frac[1] * target.h, frac[2] * target.w, frac[3] * target.h)
    else:
        r = fraction_rect(place_fraction(where or "full"), target.rect, gap)
    _remember([w])
    notes = _apply([(w, r)])
    _front([w])
    out = f"Moved {w.name()} to {where or 'the same place'} on {target.name}."
    return out + (" " + "; ".join(notes) + "." if notes else "")


def restore() -> str:
    """Put the windows of the last arrange or place back where they were."""
    if not _history:
        return "There's nothing to put back: I haven't moved any windows."
    last = _history.pop()
    done = []
    for el, r, full, mini, name in last:
        if _attr(el, "AXRole") is None:
            continue  # closed since
        _set_frame(el, r)
        if mini:
            _set(el, "AXMinimized", True)
        elif full:
            _set(el, "AXFullScreen", True)
        done.append(name)
    return f"Put {len(done)} window(s) back: " + "; ".join(done) + "." if done else "Those windows are closed now."
