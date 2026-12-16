"""Watch mode's marker: a ring on screen where Samantha clicks or types, so the user can follow along.

A click-through, non-activating panel above everything, shown for a moment at a screen point (Accessibility
coordinates: origin top-left of the main screen). AppKit may only be touched on the main thread, so show() hands
the work to it; without a running main loop (tests, headless runs) nothing is drawn.
"""

from __future__ import annotations

import time

SIZE = 44.0
SHOW_S = 0.9

_panel: list = []
_shown_at = [0.0]


def _make():
    from AppKit import (NSBackingStoreBuffered, NSBezierPath, NSColor, NSPanel, NSScreenSaverWindowLevel, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSMakeRect

    class SamMarkerRing(NSView):
        def drawRect_(self, rect):
            b = self.bounds()
            ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(4, 4, b.size.width - 8, b.size.height - 8))
            NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.42, 0.21, 0.22).setFill()
            ring.fill()
            ring.setLineWidth_(3.0)
            NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.42, 0.21, 0.95).setStroke()
            ring.stroke()
            dot = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(b.size.width / 2 - 3, b.size.height / 2 - 3, 6, 6))
            NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.42, 0.21, 1.0).setFill()
            dot.fill()

    win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, SIZE, SIZE), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)  # clicks go through to the app underneath
    win.setLevel_(NSScreenSaverWindowLevel)
    win.setHidesOnDeactivate_(False)
    win.setReleasedWhenClosed_(False)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
                               | NSWindowCollectionBehaviorStationary)
    win.setContentView_(SamMarkerRing.alloc().initWithFrame_(NSMakeRect(0, 0, SIZE, SIZE)))
    return win


def cocoa_origin(x: float, y: float, screen_h: float) -> tuple[float, float]:
    """The panel's bottom-left corner for a ring centred on (x, y) given in top-left screen coordinates."""
    return x - SIZE / 2, screen_h - y - SIZE / 2


def _show_main(x: float, y: float) -> None:
    from AppKit import NSScreen

    if not _panel:
        _panel.append(_make())
    win = _panel[0]
    h = NSScreen.screens()[0].frame().size.height
    ox, oy = cocoa_origin(x, y, h)
    win.setFrameOrigin_((ox, oy))
    win.setAlphaValue_(1.0)
    win.orderFrontRegardless()
    _shown_at[0] = time.monotonic()
    stamp = _shown_at[0]

    def hide():
        if _shown_at[0] == stamp:  # not moved to a newer spot meanwhile
            win.animator().setAlphaValue_(0.0)

    from PyObjCTools import AppHelper

    AppHelper.callLater(SHOW_S, hide)


def show(x: float, y: float) -> None:
    """Show the ring at screen point (x, y) for a moment (from any thread)."""
    from . import ui_bridge

    if ui_bridge.active():
        ui_bridge.send({"t": "ring", "x": float(x), "y": float(y)})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_show_main, float(x), float(y))
    except Exception as e:  # noqa: BLE001
        print(f"[ui] marker: {e!r}", flush=True)


# -- hand mode's grip: the window corner or edge a closed hand would resize -------------------------------------
GRIP_SIZE = 76.0     # the square drawn around a corner
GRIP_BAR = 14.0      # how thick an edge's bar is

_grip: list = []


def grip_frame(rect, handle: str, point, screen_h: float) -> tuple[float, float, float, float]:
    """The highlight panel's frame (Cocoa: bottom-left origin) for a grip on window rect (top-left origin)."""
    x, y, w, h = rect
    px, py = point
    if handle == "move":     # a window that's only a sliver on screen: the whole visible part
        return x, screen_h - y - h, w, h
    if len(handle) == 2:
        return px - GRIP_SIZE / 2, screen_h - py - GRIP_SIZE / 2, GRIP_SIZE, GRIP_SIZE
    if handle in ("l", "r"):
        return px - GRIP_BAR / 2, screen_h - y - h, GRIP_BAR, h
    return x, screen_h - py - GRIP_BAR / 2, w, GRIP_BAR


def _make_grip():
    from AppKit import (NSBackingStoreBuffered, NSBezierPath, NSColor, NSPanel, NSScreenSaverWindowLevel, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSMakePoint, NSMakeRect

    class SamGripView(NSView):
        handle = "br"
        active = False

        def drawRect_(self, rect):
            b = self.bounds()
            w, h = b.size.width, b.size.height
            a = 1.0 if self.active else 0.75
            orange = NSColor.colorWithCalibratedRed_green_blue_alpha_
            if self.handle == "move":
                box = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(2, 2, w - 4, h - 4), 6, 6)
                orange(1.0, 0.42, 0.21, 0.28 if self.active else 0.16).setFill()
                box.fill()
                box.setLineWidth_(4.0)
                orange(1.0, 0.42, 0.21, a).setStroke()
                box.stroke()
            elif len(self.handle) == 2:
                cx, cy = w / 2, h / 2
                NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.42, 0.21, 0.3 if self.active else 0.16)\
                    .setFill()
                NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(6, 6, w - 12, h - 12)).fill()
                sx = 1 if "l" in self.handle else -1       # the arms point into the window
                sy = -1 if "t" in self.handle else 1       # (Cocoa's y goes up)
                arm = w / 2 - 8
                p = NSBezierPath.bezierPath()
                p.moveToPoint_(NSMakePoint(cx + sx * arm, cy))
                p.lineToPoint_(NSMakePoint(cx, cy))
                p.lineToPoint_(NSMakePoint(cx, cy + sy * arm))
                p.setLineWidth_(8.0 if self.active else 6.0)
                p.setLineCapStyle_(1)    # round
                p.setLineJoinStyle_(1)
                orange(1.0, 0.42, 0.21, a).setStroke()
                p.stroke()
            else:
                orange(1.0, 0.42, 0.21, 0.9 if self.active else 0.6).setFill()
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(3, 3, w - 6, h - 6), 4, 4).fill()

    win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, GRIP_SIZE, GRIP_SIZE), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)
    win.setLevel_(NSScreenSaverWindowLevel)
    win.setHidesOnDeactivate_(False)
    win.setReleasedWhenClosed_(False)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
                               | NSWindowCollectionBehaviorStationary)
    win.setContentView_(SamGripView.alloc().initWithFrame_(NSMakeRect(0, 0, GRIP_SIZE, GRIP_SIZE)))
    return win


def _show_grip_main(rect, handle, point, active) -> None:
    from AppKit import NSScreen

    if not _grip:
        _grip.append(_make_grip())
    win = _grip[0]
    ox, oy, w, h = grip_frame(rect, handle, point, NSScreen.screens()[0].frame().size.height)
    win.setFrame_display_(((ox, oy), (w, h)), False)
    view = win.contentView()
    view.setFrame_(((0, 0), (w, h)))
    view.handle, view.active = handle, bool(active)
    view.setNeedsDisplay_(True)
    win.setAlphaValue_(1.0)
    win.orderFrontRegardless()


def _hide_grip_main() -> None:
    if _grip:
        _grip[0].orderOut_(None)


def show_grip(rect, handle: str, point, active: bool = False) -> None:
    """Light up the corner or edge (handle) of window rect that a closed hand would resize (from any thread)."""
    from . import ui_bridge

    if ui_bridge.active():
        ui_bridge.send({"t": "grip", "handle": handle, "active": bool(active),
                        "frame": list(grip_frame(tuple(map(float, rect)), handle, tuple(map(float, point)),
                                                 _primary_h()))})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_show_grip_main, tuple(map(float, rect)), handle, tuple(map(float, point)), active)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] grip: {e!r}", flush=True)


def _primary_h() -> float:
    """The main screen's height (thread-safe, unlike NSScreen)."""
    import Quartz

    return float(Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height)


def hide_grip() -> None:
    from . import ui_bridge

    if ui_bridge.active():
        ui_bridge.send({"t": "grip_hide"})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_hide_grip_main)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] grip: {e!r}", flush=True)
