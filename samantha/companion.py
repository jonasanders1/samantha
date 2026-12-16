"""The companion: a small mark in Samantha's look that shows what she is doing and where.

States: idle (hidden), listening and thinking (a small mark by the pointer, bars moving), working (it flies to the
control she acts on, with a short trail; in background mode this is the only sign of where she works, since the
mouse doesn't move), paused (amber: the user took the mouse or keyboard), error (one shake and a few words), done
(a green moment, then hidden). It extends marker.py's ring: with the companion on, it takes the ring's place.

Reduce Motion (System Settings > Accessibility > Display) is respected: no flight, no trail, no shake; it just
appears where it should be.

The flight is a quadratic curve that arcs up the screen, and the trail is a few fading dots behind it, after
Freefall's Flight.swift and BuddyModel.swift (https://github.com/walidboulanouar/freefall, MIT License,
Copyright (c) 2026 Freefall contributors).

Everything above the AppKit part is pure and tested. AppKit only on the main thread: the public calls hand the
work to it; without a running main loop (tests, headless) nothing is drawn. Accessibility points (y down).
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

STATES = ("idle", "listening", "thinking", "working", "paused", "error", "done")
SIZE = 26.0                 # the mark's diameter
OFFSET = (18.0, 20.0)       # from the pointer, so it never covers what the user points at
DONE_S = 1.2                # done: shown this long, then hidden
ERROR_S = 3.5
SHAKE_S = 0.45
TRAIL = 7                   # dots behind it in flight
TRAIL_STEP = 0.028          # seconds between them
MAX_TEXT = 40

STYLE = {  # ring/bars colour (brand.COLORS names), whether the bars move
    "listening": ("accent", True), "thinking": ("accent", True), "working": ("accent", False),
    "paused": ("waiting", False), "error": ("failed", False), "done": ("done", False), "idle": ("idle", False),
}
ENABLED = [True]            # the menu's "Show companion" (ui.companion in config.yaml)


# -- pure: the flight, the shake, where it rests ---------------------------------------------------------------
@dataclass
class Flight:
    start: tuple
    control: tuple
    end: tuple
    duration: float
    t0: float

    @staticmethod
    def plan(s, t, at: float) -> "Flight":
        dx, dy = t[0] - s[0], t[1] - s[1]
        d = max(0.001, math.hypot(dx, dy))
        mid = ((s[0] + t[0]) / 2, (s[1] + t[1]) / 2)
        n = (-dy / d, dx / d)
        if n[1] > 0 or (n[1] == 0 and n[0] > 0):  # the normal that points up the screen (y down)
            n = (-n[0], -n[1])
        lift = min(140.0, d * 0.22)
        return Flight(tuple(s), (mid[0] + n[0] * lift, mid[1] + n[1] * lift), tuple(t), flight_duration(d), at)

    def progress(self, now: float) -> float:
        return min(max((now - self.t0) / self.duration, 0.0), 1.0) if self.duration > 0 else 1.0

    def done(self, now: float) -> bool:
        return now >= self.t0 + self.duration

    def point(self, e: float) -> tuple:
        a, b, c = (1 - e) ** 2, 2 * (1 - e) * e, e * e
        return (a * self.start[0] + b * self.control[0] + c * self.end[0],
                a * self.start[1] + b * self.control[1] + c * self.end[1])

    def at(self, now: float) -> tuple:
        return self.point(ease(self.progress(now)))

    def trail(self, now: float) -> list[tuple[tuple, float, float]]:
        """(point, diameter, opacity) of the dots behind it, newest first; none once it has landed."""
        if self.done(now):
            return []
        out = []
        for i in range(1, TRAIL + 1):
            t = now - i * TRAIL_STEP
            if t <= self.t0:
                break
            k = (i - 1) / (TRAIL - 1)
            out.append((self.point(ease(self.progress(t))), 8 - 6 * k, 0.5 * (1 - k)))
        return out


def ease(u: float) -> float:
    return 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2


def flight_duration(distance: float) -> float:
    return min(0.7, max(0.22, 0.18 + distance / 2600))


def shake(t: float, reduce_motion: bool = False) -> float:
    """Sideways offset of the error shake t seconds after it started (one short shake)."""
    if reduce_motion or t < 0 or t >= SHAKE_S:
        return 0.0
    return 7.0 * math.sin(2 * math.pi * 4 * t) * (1 - t / SHAKE_S)


def rest(pointer, screen) -> tuple:
    """Where the mark sits by the pointer: below right of it, kept on its screen."""
    sx, sy, sw, sh = screen
    x = min(max(pointer[0] + OFFSET[0], sx + SIZE / 2 + 4), sx + sw - SIZE / 2 - 4)
    y = min(max(pointer[1] + OFFSET[1], sy + SIZE / 2 + 4), sy + sh - SIZE / 2 - 4)
    if pointer[0] + OFFSET[0] + SIZE / 2 > sx + sw - 4:  # no room on the right: go left of the pointer
        x = pointer[0] - OFFSET[0]
    return x, y


def short(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1].rstrip() + "…"


@dataclass
class Model:
    """The companion's state over time (no AppKit): what to draw at a moment."""
    state: str = "idle"
    pos: tuple | None = None
    flight: Flight | None = None
    text: str = ""
    since: float = 0.0
    reduce_motion: bool = False
    history: list = field(default_factory=list)
    window: tuple | None = None   # the frame of the window she's working in: her words stay inside it

    def set_state(self, state: str, now: float, text: str = "", pointer=None, screen=None) -> None:
        if state not in STATES:
            raise ValueError(f"unknown companion state {state!r}")
        if state == "done" and self.state not in ("working", "thinking"):
            state = "idle"  # "ready" after just listening (nothing heard) isn't something done
        if state == self.state and not text:
            return
        self.state, self.text, self.since = state, short(text), now
        self.history.append(state)
        if state in ("listening", "thinking") and pointer is not None and screen is not None:
            self.window = None
            self.move(rest(pointer, screen), now)

    def work_at(self, point, now: float, window=None) -> None:
        """She acts at point (in window, its frame, when known): fly there (or appear there with Reduce Motion)."""
        self.state, self.since, self.text, self.window = "working", now, "", window
        self.history.append("working")
        self.move(tuple(point), now)

    def move(self, point, now: float) -> None:
        point = (float(point[0]), float(point[1]))
        if self.pos is None or self.reduce_motion:
            self.pos, self.flight = point, None
            return
        current = self.flight.at(now) if self.flight else self.pos
        self.flight = Flight.plan(current, point, now)
        self.pos = point

    def visible(self, now: float) -> bool:
        if self.state == "idle" or self.pos is None:
            return False
        if self.state == "done":
            return now - self.since < DONE_S
        if self.state == "error":
            return now - self.since < ERROR_S
        return True

    def frame(self, now: float) -> dict:
        """What to draw now: point, trail, sideways shake, state, text, and whether it still animates."""
        if not self.visible(now):
            return {"visible": False, "animating": self.state in ("done", "error") and self.pos is not None
                    and now - self.since < ERROR_S}
        flying = self.flight is not None and not self.flight.done(now)
        p = self.flight.at(now) if flying else self.pos
        dx = shake(now - self.since, self.reduce_motion) if self.state == "error" else 0.0
        moving_bars = STYLE[self.state][1] and not self.reduce_motion
        return {"visible": True, "point": (p[0] + dx, p[1]), "trail": self.flight.trail(now) if flying else [],
                "state": self.state, "text": self.text, "window": self.window,
                "animating": flying or moving_bars or self.state in ("done", "error") or dx != 0.0}


# -- AppKit (main thread) ---------------------------------------------------------------------------------------
_model = Model()
_panel: list = []
_ticking = [False]
_lock = threading.Lock()


def text_x(x: float, width: float, right: float | None = None, left: float | None = None) -> float:
    """Left edge of the words (width wide) beside the mark at x: right of it when they fit before `right`, else left
    of it; then kept between left and right (Accessibility points; 4 points of air at each edge)."""
    r = SIZE / 2
    bx = x + r + 6 if right is None or x + r + 6 + width <= right - 4 else x - r - 6 - width
    if left is not None and bx < left + 4:
        bx = left + 4
    if right is not None and bx + width > right - 4 and (left is None or right - 4 - width >= left + 4):
        bx = right - 4 - width
    return bx


def bounds_x(screen_right: float | None, window=None) -> tuple[float | None, float | None]:
    """(left, right) the words may use: the window's, within the screen's right edge."""
    if not window:
        return None, screen_right
    wl, wr = float(window[0]), float(window[0]) + float(window[2])
    return wl, (wr if screen_right is None else min(wr, screen_right))


def draw_mark(point, state: str, text: str, ox: float, oy: float, phase: float = 0.0, trail=(),
              right: float | None = None, window=None) -> None:
    """Draw the mark (and its trail and text) into the current flipped context; (ox, oy) is its top-left corner
    in Accessibility points; right: the screen's right edge; window: the frame her words stay inside. Used by the
    panel and the sample images."""
    from AppKit import NSBezierPath, NSMakeRect

    from . import brand

    color, moving = STYLE.get(state, STYLE["working"])
    for (tx, ty), d, a in trail:
        brand.color(color, a).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(tx - ox - d / 2, ty - oy - d / 2, d, d)).fill()
    x, y = point[0] - ox, point[1] - oy
    r = SIZE / 2
    if state == "working":  # a soft halo where she acts
        brand.color(color, 0.18).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - r - 7, y - r - 7, SIZE + 14, SIZE + 14)).fill()
    if state == "listening":  # a ring around it: she's all ears
        ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - r - 5, y - r - 5, SIZE + 10, SIZE + 10))
        ring.setLineWidth_(1.5)
        brand.color(color, 0.45).setStroke()
        ring.stroke()
    elif state == "thinking":  # an arc going round: working it out
        from AppKit import NSMakePoint

        arc = NSBezierPath.bezierPath()
        start = (phase * 240.0) % 360.0
        arc.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_(NSMakePoint(x, y), r + 5, start,
                                                                           start + 110)
        arc.setLineWidth_(2.5)
        arc.setLineCapStyle_(1)
        brand.color(color, 0.9).setStroke()
        arc.stroke()
    disc = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - r, y - r, SIZE, SIZE))
    brand.color("bg", 0.96).setFill()
    disc.fill()
    disc.setLineWidth_(2.0)
    brand.color(color).setStroke()
    disc.stroke()
    level = (0.55 + 0.45 * math.sin(phase * 2.2)) if moving else None
    heights = brand.bar_heights(level, phase * 3.0)
    s = (SIZE - 9) / 44.0       # the bars span about 44 of the logo's 64: fill the disc with them
    brand.color(color).setFill()
    for (bx, _, _), (by, bh) in zip(brand.BARS, heights):
        rr = NSMakeRect(x + (bx - 32) * s, y + (by - 32) * s, brand.BAR_W * s, bh * s)
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rr, brand.BAR_R * s, brand.BAR_R * s).fill()
    if text:
        from AppKit import NSFontAttributeName, NSForegroundColorAttributeName
        from Foundation import NSString

        attrs = {NSFontAttributeName: brand.font(12, "medium"), NSForegroundColorAttributeName: brand.color("text")}
        t = NSString.stringWithString_(text)
        sz = t.sizeWithAttributes_(attrs)
        bw = sz.width + 20
        lo, hi = bounds_x(right, window)
        bx = text_x(point[0], bw, hi, lo) - ox  # right of the mark, else left of it; inside the window
        box = NSMakeRect(bx, y - 11, bw, 22)
        pill = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(box, 11, 11)
        brand.color("card", 0.96).setFill()
        pill.fill()
        pill.setLineWidth_(1.0)
        brand.color(color, 0.9).setStroke()
        pill.stroke()
        t.drawAtPoint_withAttributes_((box.origin.x + 10, y - sz.height / 2), attrs)


def _reduce_motion() -> bool:
    try:
        from AppKit import NSWorkspace

        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        return False


def _make():
    from AppKit import (NSBackingStoreBuffered, NSColor, NSPanel, NSScreenSaverWindowLevel, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSMakeRect

    class SamCompanionView(NSView):
        ox = 0.0
        oy = 0.0

        def isFlipped(self):
            return True

        def drawRect_(self, rect):
            now = time.monotonic()
            f = _model.frame(now)
            if f.get("visible"):
                draw_mark(f["point"], f["state"], f["text"], self.ox, self.oy, phase=now, trail=f["trail"],
                          right=self.ox + self.bounds().size.width, window=f.get("window"))

    win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 100, 100), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)  # never in the user's way
    win.setLevel_(NSScreenSaverWindowLevel)
    win.setHidesOnDeactivate_(False)
    win.setReleasedWhenClosed_(False)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
                               | NSWindowCollectionBehaviorStationary)
    win.setContentView_(SamCompanionView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 100)))
    return win


def _tick() -> None:
    """Redraw while something moves (about 30 times a second), then stop."""
    from PyObjCTools import AppHelper

    if not _panel:
        _ticking[0] = False
        return
    win = _panel[0]
    f = _model.frame(time.monotonic())
    if f.get("visible"):
        win.orderFrontRegardless()
    win.contentView().setNeedsDisplay_(True)
    if f.get("animating"):
        AppHelper.callLater(1 / 30, _tick)
    else:
        _ticking[0] = False
        if not f.get("visible"):
            win.orderOut_(None)


def _update_main() -> None:
    from . import guide_overlay

    if not _panel:
        _panel.append(_make())
    win = _panel[0]
    ss, ph = guide_overlay._screens()
    ux, uy, uw, uh = guide_overlay.union(ss)
    if win.frame().size.width != uw or win.frame().size.height != uh:
        win.setFrame_display_(((ux, ph - uy - uh), (uw, uh)), False)
        win.contentView().setFrame_(((0, 0), (uw, uh)))
    win.contentView().ox, win.contentView().oy = ux, uy
    _model.reduce_motion = _reduce_motion()
    if not _ticking[0]:
        _ticking[0] = True
        _tick()


def _pointer_and_screen():
    try:
        import Quartz as Q

        from . import guide

        loc = Q.CGEventGetLocation(Q.CGEventCreate(None))
        p = (loc.x, loc.y)
        from . import guide_overlay

        return p, guide.screen_for(p, guide_overlay.screens())
    except Exception:
        return None, None


def snapshot(model: Model, reduce_motion: bool = False) -> dict:
    """The model for the Swift UI, monotonic times turned into wall clock (time.time()) seconds."""
    off = time.time() - time.monotonic()
    f = model.flight
    return {"t": "companion", "state": model.state, "text": model.text, "since": model.since + off,
            "pos": list(model.pos) if model.pos else None, "window": list(model.window) if model.window else None,
            "reduce_motion": reduce_motion,
            "flight": {"start": list(f.start), "control": list(f.control), "end": list(f.end),
                       "duration": f.duration, "t0": f.t0 + off} if f else None}


def _post(fn) -> None:
    if not ENABLED[0]:
        return
    from . import ui_bridge

    if ui_bridge.active():  # the Swift UI animates it (scripts/app/ui/Overlays.swift); the model stays here
        with _lock:
            _model.reduce_motion = _reduce_motion()
            fn()
            ui_bridge.send(snapshot(_model, _model.reduce_motion) | {"event": f"companion:{_model.state}"})
        return
    try:
        from PyObjCTools import AppHelper

        def go():
            fn()
            _update_main()

        AppHelper.callAfter(go)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] companion: {e!r}", flush=True)


def set_state(state: str, text: str = "") -> None:
    """From any thread: listening, thinking, working, paused, error (with a few words), done, idle."""
    if not ENABLED[0]:
        return
    pointer, screen = _pointer_and_screen() if state in ("listening", "thinking") else (None, None)
    _post(lambda: _model.set_state(state, time.monotonic(), text, pointer, screen))


def work_at(x: float, y: float) -> None:
    """From any thread: she is acting at screen point (x, y)."""
    if not ENABLED[0]:
        return
    from . import fit

    window = fit.window_at((float(x), float(y)))
    _post(lambda: _model.work_at((float(x), float(y)), time.monotonic(), window))


def enable(on: bool) -> None:
    ENABLED[0] = bool(on)
    from . import ui_bridge

    if not on and ui_bridge.active():
        ui_bridge.send({"t": "companion", "off": True})
        return
    if not on:
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(lambda: _panel and _panel[0].orderOut_(None))
        except Exception:
            pass


def menu_state(state: str) -> str | None:
    """The menu bar's state -> the companion's (None: leave it as it is)."""
    return {"listening": "listening", "thinking": "thinking", "waiting": "paused", "ready": "done",
            "paused": "idle", "loading": "idle"}.get(state)
