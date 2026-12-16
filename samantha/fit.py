"""Keeping on-screen hints (the confirmation pill, Guide's tags and answer card, the companion's words) inside the
window they point into, and on its screen.

All rects are (x, y, w, h) in Accessibility points: origin top-left of the main screen, y down. CGWindowList uses the
same coordinates, so window_at needs no conversion.
"""

from __future__ import annotations

import os


def area(screen, window=None, margin: float = 8.0) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) a hint may use: the window's part of the screen, inset by margin. Just the screen
    when there's no window, or too little of it on this screen to hold anything."""
    sx, sy, sw, sh = (float(v) for v in screen)
    l, t, r, b = sx, sy, sx + sw, sy + sh
    if window:
        wx, wy, ww, wh = (float(v) for v in window)
        l2, t2, r2, b2 = max(l, wx), max(t, wy), min(r, wx + ww), min(b, wy + wh)
        if r2 - l2 > 4 * margin and b2 - t2 > 4 * margin:
            l, t, r, b = l2, t2, r2, b2
    return l + margin, t + margin, r - margin, b - margin


def _one(v: float, size: float, lo: float, hi: float, olo: float, ohi: float) -> float:
    if size <= hi - lo:
        return min(max(v, lo), hi - size)
    return max(min(max(v, olo), ohi - size), olo)  # wider than the window: keep it on the screen instead


def clamp(x: float, y: float, w: float, h: float, screen, window=None, margin: float = 8.0) -> tuple:
    """Move a w x h rect the least so it sits inside the window (and its screen) with margin; on the screen alone
    in a direction where the window is too small for it."""
    il, it, ir, ib = area(screen, window, margin)
    ol, ot, or_, ob = area(screen, None, margin)
    return _one(x, w, il, ir, ol, or_), _one(y, h, it, ib, ot, ob), w, h


def window_at(point) -> tuple | None:
    """The frame (x, y, w, h) of the frontmost ordinary window (not ours) under point, else None. Needs no
    permission: window bounds are public."""
    try:
        import Quartz as Q

        info = Q.CGWindowListCopyWindowInfo(
            Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []
    except Exception:
        return None
    return pick_window(info, point, os.getpid())


def pick_window(info, point, own_pid: int) -> tuple | None:
    """From CGWindowList entries (front to back): the first normal-level window of another app containing point."""
    px, py = float(point[0]), float(point[1])
    for w in info:
        if int(w.get("kCGWindowLayer", 1)) != 0 or int(w.get("kCGWindowOwnerPID", -1)) == own_pid:
            continue
        b = w.get("kCGWindowBounds") or {}
        x, y, ww, wh = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
        if ww < 60 or wh < 40:
            continue
        if x <= px < x + ww and y <= py < y + wh:
            return x, y, ww, wh
    return None
