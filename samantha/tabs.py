"""Samantha reorders browser tabs: lists a Chrome window's tabs, moves one tab (to a place, or to another or a
new window), sorts a window's tabs by site or title (same site together), or puts them in an order she's
given. Chrome-family browsers answer AppleScript with stable tab ids (the order is read and checked that way); tabs
are moved by dragging them in the tab strip, because Chrome's AppleScript "move" reopens a tab blank. Safari
has no tab ids, so it isn't covered.
Nothing here closes a tab the user had open.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from urllib.parse import urlparse

CHROMES = ("Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium", "Vivaldi")
SEP = "␞"  # between fields in AppleScript output (never in a title)


@dataclass
class Tab:
    window: int      # 1 = front window
    index: int       # 1-based position in its window
    id: int
    title: str
    url: str
    wid: int = 0     # the window's id (stable; its number changes when another window comes forward)

    @property
    def site(self) -> str:
        host = urlparse(self.url).hostname or self.url.split(":")[0]
        return re.sub(r"^www\d?\.", "", host or "")


def _app(app: str | None) -> str:
    a = (app or "Google Chrome").strip()
    low = a.lower()
    for c in CHROMES:
        if low in c.lower() or c.lower().startswith(low):
            return c
    raise ValueError(f"I can reorder tabs in {', '.join(CHROMES)}, not {a}.")


def _osa(script: str, timeout: float = 15) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300] or "AppleScript failed")
    return r.stdout.rstrip("\n")


def read(app: str | None = None) -> list[Tab]:
    a = _app(app)
    out = _osa(f'''tell application "{a}"
  set out to ""
  set wi to 0
  repeat with w in windows
    set wi to wi + 1
    set ti to 0
    repeat with t in tabs of w
      set ti to ti + 1
      set out to out & wi & "{SEP}" & (id of w) & "{SEP}" & ti & "{SEP}" & (id of t) & "{SEP}" & (title of t) & "{SEP}" & (URL of t) & linefeed
    end repeat
  end repeat
  return out
end tell''')
    tabs = []
    for line in out.splitlines():
        p = line.split(SEP)
        if len(p) >= 6 and p[0].isdigit():
            tabs.append(Tab(int(p[0]), int(p[2]), int(p[3]), p[4], SEP.join(p[5:]), int(p[1])))
    return tabs


def window_titles(app: str | None = None) -> list[str]:
    a = _app(app)
    out = _osa(f'tell application "{a}" to get given name of every window')
    return [s.strip() for s in out.split(",")] if out else []


def describe(app: str | None = None, window=None) -> str:
    a = _app(app)
    tabs = read(a)
    if not tabs:
        return f"{a} has no windows open."
    wins = sorted({t.window for t in tabs})
    if window not in (None, "", "all"):
        wins = [_window_n(tabs, window)]
    lines = []
    for wn in wins:
        mine = [t for t in tabs if t.window == wn]
        lines.append(f"Window {wn}{' (front)' if wn == 1 else ''}: {len(mine)} tabs")
        lines += [f"  {t.index}. {t.title[:70] or '(untitled)'} — {t.site}" for t in mine]
    return "\n".join(lines)


def _window_n(tabs: list[Tab], window) -> int:
    """A window by number (1 = front) or by a word in one of its tabs' titles or addresses."""
    if window in (None, ""):
        return 1
    s = str(window).strip().lower()
    if s in ("front", "this", "current"):
        return 1
    if s.isdigit():
        n = int(s)
        if any(t.window == n for t in tabs):
            return n
        raise ValueError(f"There's no window {n}.")
    for t in tabs:
        if s in t.title.lower() or s in t.url.lower():
            return t.window
    raise ValueError(f"No window has a tab matching {window!r}.")


def find_tab(tabs: list[Tab], spec, window: int | None = None) -> Tab:
    """A tab by its number in the window, or a word in its title or address (front window first)."""
    s = str(spec).strip()
    pool = [t for t in tabs if window is None or t.window == window]
    if s.isdigit():
        for t in pool:
            if t.index == int(s):
                return t
        raise ValueError(f"There's no tab {s}.")
    q = s.lower()
    for test in (lambda t: q == t.site, lambda t: q in t.title.lower(), lambda t: q in t.url.lower()):
        for t in sorted(pool, key=lambda t: (t.window, t.index)):
            if test(t):
                return t
    raise ValueError(f"No tab matches {spec!r}.")


def sorted_ids(tabs: list[Tab], by: str = "site") -> list[int]:
    """A window's tab ids in the new order. site: tabs of one site together, the sites in the order they first
    appear (so the first tab stays first); title / url: alphabetical; site_az: sites alphabetical."""
    by = (by or "site").lower()
    if by in ("title", "name"):
        return [t.id for t in sorted(tabs, key=lambda t: (t.title.lower(), t.index))]
    if by in ("url", "address"):
        return [t.id for t in sorted(tabs, key=lambda t: (t.url.lower(), t.index))]
    if by in ("site_az", "domain_az", "alphabetical"):
        return [t.id for t in sorted(tabs, key=lambda t: (t.site, t.index))]
    first: dict[str, int] = {}
    for t in tabs:
        first.setdefault(t.site, t.index)
    return [t.id for t in sorted(tabs, key=lambda t: (first[t.site], t.index))]


def _front_window(a: str, wid: int) -> None:
    """That window to the front and the browser active: dragging tabs needs its tab strip on screen."""
    from . import uiax

    _osa(f'''tell application "{a}"
  set index of (first window whose id is {wid}) to 1
  activate
end tell''')
    app, _ = uiax.running_app(a)
    for _ in range(20):  # a full-screen window switches Space first
        time.sleep(0.1)
        if app is not None and app.isActive():
            break
    time.sleep(0.6)


def _strip(a: str, count: int) -> list[tuple[float, float, float, float]]:
    """The front window's tabs on screen (x, y, w, h), left to right, from its tab strip (Accessibility)."""
    from . import uiax

    app, _ = uiax.running_app(a)
    if app is None:
        raise RuntimeError(f"{a} isn't running.")
    el = uiax._app_el(app)
    win = uiax._window(el)
    found: list = []

    def walk(e, d=0):
        if found or d > 10:
            return
        role = uiax._attr(e, "AXRole")
        if role == "AXWebArea":
            return
        if role == "AXTabGroup":
            kids = [c for c in uiax._attr(e, "AXChildren") or [] if uiax._attr(c, "AXRole") == "AXRadioButton"]
            rects = [r for r in (uiax._rect(c) for c in kids) if r]
            if len(rects) == count:
                found.append(sorted(rects))
                return
        for c in uiax._attr(e, "AXChildren") or []:
            walk(c, d + 1)
    if win is not None:
        walk(win)
    if not found:
        raise RuntimeError(f"I can't see {a}'s tab strip (it needs to be on screen with all {count} tabs showing).")
    return found[0]


def _drag(x0: float, y: float, x1: float) -> None:
    """Press on a tab, slide it sideways, let go: like a hand. The user touching the mouse stops it."""
    import Quartz as Q

    from . import uiax

    uiax._check_abort()
    uiax._drive()
    back = Q.CGEventGetLocation(Q.CGEventCreate(None))
    uiax._post_mouse(Q, Q.kCGEventMouseMoved, x0, y)
    time.sleep(0.05)
    uiax._post_mouse(Q, Q.kCGEventLeftMouseDown, x0, y)
    x = x0
    try:
        time.sleep(0.08)
        steps = 18
        for i in range(1, steps + 1):  # past Chrome's drag threshold first, then along the strip
            x = x0 + (x1 - x0) * i / steps
            uiax._post_mouse(Q, Q.kCGEventLeftMouseDragged, x, y + (1 if i % 2 else 0))
            time.sleep(0.016)
        time.sleep(0.12)
    finally:
        uiax._post_mouse(Q, Q.kCGEventLeftMouseUp, x, y)
    time.sleep(0.25)
    uiax._post_mouse(Q, Q.kCGEventMouseMoved, back.x, back.y)  # the pointer back where the user had it


def _ids(a: str, wid: int) -> list[int]:
    return [t.id for t in read(a) if t.wid == wid]


def _reorder(a: str, wn: int, ids: list[int]) -> None:  # wn: the window's number now
    """Put window wn's tabs in this order of tab ids, by dragging them in its tab strip. (Chrome's AppleScript
    "move" reopens a tab as a blank New Tab, so it can't be used.) Checks the order after every drag."""
    wid = next(t.wid for t in read(a) if t.window == wn)
    now = _ids(a, wid)
    if sorted(now) != sorted(ids):
        raise RuntimeError("The tabs changed while I was sorting them; nothing was moved.")
    if now == ids:
        return
    _front_window(a, wid)
    for i, want in enumerate(ids):
        now = _ids(a, wid)
        if now[i] == want:
            continue
        for attempt in range(2):
            rects = _strip(a, len(now))
            j = now.index(want)
            src, dst = rects[j], rects[i]
            y = src[1] + src[3] / 2
            # Moving left: aim at the slot's left part; Chrome swaps once the tab passes a neighbour's middle.
            _drag(src[0] + src[2] / 2, y, dst[0] + min(dst[2] * 0.3, 40))
            now = _ids(a, wid)
            if now[i] == want:
                break
        else:
            raise RuntimeError(f"Dragging tab {j + 1} to place {i + 1} didn't take; I stopped there.")


def sort(app: str | None = None, window=None, by: str = "site") -> str:
    a = _app(app)
    tabs = read(a)
    wn = _window_n(tabs, window)
    mine = [t for t in tabs if t.window == wn]
    ids = sorted_ids(mine, by)
    if ids == [t.id for t in mine]:
        return f"The tabs in window {wn} are already in that order."
    wid = mine[0].wid
    _reorder(a, wn, ids)
    after = [t for t in read(a) if t.wid == wid]
    sites: list[str] = []
    for t in after:
        if t.site not in sites:
            sites.append(t.site)
    return (f"Sorted {len(after)} tabs in {a} by {by}: " + ", ".join(sites[:12])
            + ("…" if len(sites) > 12 else "") + ".")


def order(app: str | None = None, window=None, tabs_in_order: list | None = None) -> str:
    """Put the named tabs first, in this order; the rest keep their order after them."""
    a = _app(app)
    tabs = read(a)
    wn = _window_n(tabs, window)
    mine = [t for t in tabs if t.window == wn]
    picked: list[Tab] = []
    for spec in tabs_in_order or []:
        t = find_tab([x for x in mine if x not in picked], spec)
        picked.append(t)
    ids = [t.id for t in picked] + [t.id for t in mine if t not in picked]
    _reorder(a, wn, ids)
    return f"Put {', '.join(t.title[:40] for t in picked)} first in window {wn}."


def move(app: str | None = None, tab=None, to=None, window=None) -> str:
    """Move one tab. to: a position (number, "first", "last"), "before <tab>" / "after <tab>", or "new window"
    (its own window, through Chrome's Tab menu)."""
    a = _app(app)
    tabs = read(a)
    wn = _window_n(tabs, window) if window not in (None, "") else None
    t = find_tab(tabs, tab if tab not in (None, "") else "1", wn)
    dest = str(to if to not in (None, "") else "first").strip().lower()
    mine = [x for x in tabs if x.window == t.window]
    if dest in ("new window", "new", "own window", "its own window", "a new window"):
        from . import uiax

        _osa(f'''tell application "{a}"
  set active tab index of window {t.window} to {t.index}
  set index of window {t.window} to 1
  activate
end tell''')
        time.sleep(0.4)
        res = uiax.menu("Tab > Move Tab to New Window", a)
        if uiax.FAILED.search(res):
            return f"Couldn't move it to a new window: {res}"
        return f"Moved \"{t.title[:50]}\" to a new window."
    if re.match(r"(?:to )?(?:the )?(?:end of |front of )?window \d+", dest):
        return "I can't move a tab to another window yet: I can put it in a new window, or reorder within one."
    rest = [x for x in mine if x.id != t.id]
    if dest in ("first", "start", "front", "beginning", "left", "leftmost"):
        pos = 0
    elif dest in ("last", "end", "right", "rightmost"):
        pos = len(rest)
    elif dest.isdigit():
        pos = max(0, min(int(dest) - 1, len(rest)))
    else:
        m = re.match(r"(before|after|next to|right of|left of) (.+)", dest)
        if not m:
            raise ValueError("Where to? Say a position, first, last, 'after <tab>', 'before <tab>' or 'new window'.")
        other = find_tab(rest, m.group(2))
        pos = rest.index(other) + (0 if m.group(1) in ("before", "left of") else 1)
    ids = [x.id for x in rest]
    ids.insert(pos, t.id)
    if ids == [x.id for x in mine]:
        return f"\"{t.title[:50]}\" is already there (tab {t.index})."
    _reorder(a, t.window, ids)
    return f"Moved \"{t.title[:50]}\" from tab {t.index} to tab {pos + 1}."
