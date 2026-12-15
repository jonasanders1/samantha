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
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_show_main, float(x), float(y))
    except Exception as e:  # noqa: BLE001
        print(f"[ui] marker: {e!r}", flush=True)
