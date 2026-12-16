"""Guide mode's drawings on screen: boxes, circles, arrows with labels, numbered steps and the answer card.

One click-through, non-activating panel over all screens; it never takes a click or the focus. Shapes come placed
by guide.py (Accessibility points, y down). Each fades after a few seconds unless it was drawn with `keep`; clear()
removes all. AppKit only on the main thread: show()/clear() hand the work to it, like marker.py.

Every label and the card start with Orbit's mark (the accent dot), so nothing drawn passes for the system's
or another app's text (an idea from Freefall's DrawLayer.swift, MIT License, Copyright (c) 2026 Freefall
contributors).
"""

from __future__ import annotations

import math
import time

from . import guide

_panel: list = []
_items: list = []          # [(placed, shown_at)]
_gen = [0]


def _rgba(hexcolor: str, a: float = 1.0):
    from . import brand

    return brand.color(hexcolor, a)


def draw_all(items, ox: float, oy: float) -> None:
    """Draw placed shapes into the current (flipped) graphics context; (ox, oy) is the context's top-left corner in
    Accessibility points. Used by the panel and by the sample images."""
    for p in items:
        _draw_one(p, ox, oy)
    for p in items:  # labels on top of every shape
        if p.label is not None:
            _draw_label(p.label, ox, oy)


def _draw_one(p, ox, oy) -> None:
    from AppKit import NSBezierPath, NSMakePoint, NSMakeRect

    c = p.color
    if p.kind == "box":
        x, y, w, h = p.rect
        r = NSMakeRect(x - ox, y - oy, w, h)
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 8, 8)
        _rgba(c, 0.14).setFill()
        path.fill()
        path.setLineWidth_(3.0)
        _rgba(c, 0.95).setStroke()
        path.stroke()
    elif p.kind == "circle":
        (cx, cy), r = p.center, p.radius
        path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r - ox, cy - r - oy, 2 * r, 2 * r))
        _rgba(c, 0.12).setFill()
        path.fill()
        path.setLineWidth_(3.5)
        _rgba(c, 0.95).setStroke()
        path.stroke()
    elif p.kind == "arrow":
        (x1, y1), (x2, y2) = p.start, p.tip
        a, b = (x1 - ox, y1 - oy), (x2 - ox, y2 - oy)
        # a gentle curve, like a hand-drawn pointer
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = max(1.0, math.hypot(dx, dy))
        ctrl = (mx - dy / d * d * 0.15, my + dx / d * d * 0.15)
        path = NSBezierPath.bezierPath()
        path.moveToPoint_(NSMakePoint(*a))
        path.curveToPoint_controlPoint1_controlPoint2_(NSMakePoint(*b), NSMakePoint(*ctrl), NSMakePoint(*ctrl))
        path.setLineWidth_(4.0)
        path.setLineCapStyle_(1)
        _rgba(c, 0.95).setStroke()
        path.stroke()
        ang = math.atan2(b[1] - ctrl[1], b[0] - ctrl[0])
        head = NSBezierPath.bezierPath()
        head.moveToPoint_(NSMakePoint(*b))
        for k in (0.45, -0.45):
            head.lineToPoint_(NSMakePoint(b[0] - 16 * math.cos(ang + k), b[1] - 16 * math.sin(ang + k)))
        head.closePath()
        _rgba(c).setFill()
        head.fill()
    elif p.kind == "step":
        (cx, cy), r = p.center, p.radius
        o = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r - ox, cy - r - oy, 2 * r, 2 * r))
        _rgba(c).setFill()
        o.fill()
        o.setLineWidth_(2.0)
        _rgba("#ffffff", 0.9).setStroke()
        o.stroke()
        _text(str(p.n), cx - ox, cy - oy, 13, "semibold", "on_accent", center=True)
    elif p.kind == "label":
        _draw_label(p, ox, oy)
    elif p.kind == "card":
        _draw_card(p, ox, oy)


def _text(s: str, x: float, y: float, size: float, weight: str, color: str, center: bool = False,
          width: float | None = None) -> float:
    """Draw text with its top-left at (x, y) (or centred on it); returns its height."""
    from AppKit import (NSFontAttributeName, NSForegroundColorAttributeName, NSMakeRect, NSMakeSize,
                        NSStringDrawingUsesLineFragmentOrigin)
    from Foundation import NSString

    from . import brand

    attrs = {NSFontAttributeName: brand.font(size, weight), NSForegroundColorAttributeName: brand.color(color)}
    t = NSString.stringWithString_(s)
    if width:
        r = t.boundingRectWithSize_options_attributes_(NSMakeSize(width, 2000), NSStringDrawingUsesLineFragmentOrigin,
                                                         attrs)
        t.drawWithRect_options_attributes_(NSMakeRect(x, y, width, r.size.height), NSStringDrawingUsesLineFragmentOrigin,
                                           attrs)
        return r.size.height
    sz = t.sizeWithAttributes_(attrs)
    if center:
        x, y = x - sz.width / 2, y - sz.height / 2
    t.drawAtPoint_withAttributes_((x, y), attrs)
    return sz.height


def _measure(s: str, size: float, weight: str) -> float:
    from AppKit import NSFontAttributeName
    from Foundation import NSString

    from . import brand

    return NSString.stringWithString_(s).sizeWithAttributes_({NSFontAttributeName: brand.font(size, weight)}).width


def _draw_label(p, ox, oy) -> None:
    from AppKit import NSBezierPath, NSMakeRect

    from . import brand

    x, y, est, h = p.rect
    w = _measure(p.text, 13, "medium") + 36   # real width: guide.py only guessed it
    if w > est:
        x -= w - est  # wider than guessed: grow to the left, so the right edge stays on screen
    r = NSMakeRect(x - ox, y - oy, w, h)
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, h / 2, h / 2)
    brand.color("card", 0.96).setFill()
    path.fill()
    path.setLineWidth_(1.5)
    _rgba(p.color, 0.9).setStroke()
    path.stroke()
    _rgba(p.color).setFill()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - ox + 10, y - oy + h / 2 - 4, 8, 8)).fill()
    _text(p.text, x - ox + 24, y - oy + (h - 17) / 2, 13, "medium", "text")


def _draw_card(p, ox, oy) -> None:
    from AppKit import NSBezierPath, NSMakeRect

    from . import brand

    x, y, w, _ = p.rect
    body_h = _text_height(p.text, 13, w - 32)
    h = 16 + 18 + 6 + body_h + 16
    r = NSMakeRect(x - ox, y - oy, w, h)
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 14, 14)
    brand.color("card", 0.97).setFill()
    path.fill()
    path.setLineWidth_(1.0)
    brand.color("border").setStroke()
    path.stroke()
    _rgba(p.color).setFill()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - ox + 16, y - oy + 20, 8, 8)).fill()
    _text("Orbit", x - ox + 30, y - oy + 15, 12, "semibold", "secondary")
    _text(p.text, x - ox + 16, y - oy + 40, 13, "regular", "text2", width=w - 32)


def _text_height(s: str, size: float, width: float) -> float:
    from AppKit import NSFontAttributeName, NSMakeSize, NSStringDrawingUsesLineFragmentOrigin
    from Foundation import NSString

    from . import brand

    r = NSString.stringWithString_(s).boundingRectWithSize_options_attributes_(
        NSMakeSize(width, 2000), NSStringDrawingUsesLineFragmentOrigin, {NSFontAttributeName: brand.font(size)})
    return r.size.height


# -- the panel (main thread) -----------------------------------------------------------------------------------
def _screens():
    from AppKit import NSScreen

    from .pill import screens_topleft

    ss = NSScreen.screens()
    ph = ss[0].frame().size.height
    frames = [((s.frame().origin.x, s.frame().origin.y), (s.frame().size.width, s.frame().size.height)) for s in ss]
    return screens_topleft(frames, ph), ph


def union(screens) -> tuple:
    xs = [s[0] for s in screens] + [s[0] + s[2] for s in screens]
    ys = [s[1] for s in screens] + [s[1] + s[3] for s in screens]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _make():
    from AppKit import (NSBackingStoreBuffered, NSColor, NSPanel, NSScreenSaverWindowLevel, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSMakeRect

    class SamGuideView(NSView):
        ox = 0.0
        oy = 0.0

        def isFlipped(self):
            return True

        def drawRect_(self, rect):
            draw_all([p for p, _ in _items], self.ox, self.oy)

    win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 100, 100), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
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
    win.setContentView_(SamGuideView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 100)))
    return win


def _show_main(placed, replace: bool) -> None:
    if not _panel:
        _panel.append(_make())
    win = _panel[0]
    screens, ph = _screens()
    ux, uy, uw, uh = union(screens)
    win.setFrame_display_(((ux, ph - uy - uh), (uw, uh)), False)
    view = win.contentView()
    view.setFrame_(((0, 0), (uw, uh)))
    view.ox, view.oy = ux, uy
    if replace:
        _items.clear()
    now = time.monotonic()
    _items.extend((p, now) for p in placed)
    view.setNeedsDisplay_(True)
    win.setAlphaValue_(1.0)
    win.orderFrontRegardless()
    _gen[0] += 1
    gen = _gen[0]
    if any(not p.keep for p in placed):
        from PyObjCTools import AppHelper

        AppHelper.callLater(guide.FADE_S, _fade, gen)


def _fade(gen: int) -> None:
    if gen != _gen[0] or not _panel:
        return  # something newer was drawn: its own timer fades it
    kept = [(p, t) for p, t in _items if p.keep]
    _items[:] = kept
    if not kept:
        _panel[0].orderOut_(None)
    else:
        _panel[0].contentView().setNeedsDisplay_(True)


def _clear_main() -> None:
    _items.clear()
    _gen[0] += 1
    if _panel:
        _panel[0].orderOut_(None)


def screens():
    """The screens as (x, y, w, h) in Accessibility points (for guide.place); one default screen headless."""
    try:
        return _screens()[0]
    except Exception:
        return [(0.0, 0.0, 1440.0, 900.0)]


def _as_dict(p) -> dict:
    from dataclasses import asdict

    return asdict(p)


_shown = [0]  # drawings sent so far: a kept drawing's timer only clears if nothing newer came


def show(placed, replace: bool = True) -> None:
    """Draw placed shapes (guide.Placed) from any thread; replace drops what was drawn before.
    A kept drawing stays until cleared (next request, Esc, or ui_guide clear), at most guide.KEEP_S seconds."""
    from . import ui_bridge

    _shown[0] += 1
    if any(getattr(p, "keep", False) for p in placed):
        import threading

        n = _shown[0]
        t = threading.Timer(guide.KEEP_S, lambda: _shown[0] == n and clear())
        t.daemon = True
        t.start()

    if ui_bridge.active():  # the Swift UI draws them (scripts/app/ui/Overlays.swift)
        ui_bridge.send({"t": "guide", "items": [_as_dict(p) for p in placed], "replace": replace,
                        "fade": guide.FADE_S, "event": "guide"})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_show_main, list(placed), replace)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] guide: {e!r}", flush=True)


def clear() -> None:
    from . import ui_bridge

    if ui_bridge.active():
        ui_bridge.send({"t": "guide_clear"})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_clear_main)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] guide: {e!r}", flush=True)
