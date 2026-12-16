"""The confirmation pill: a small "Press Send   Cancel  Yes" bubble right at the control Samantha is about to press.

Shown when a UI step needs the user's yes (uiax.risk), next to the floating question card and the spoken question:
it is an extra, not a replacement. There is no countdown and nothing runs by itself: it waits for a yes like the
rest, and closes as soon as the question is answered any way (voice, card, pill, Esc).

The idea is from Freefall's ConfirmPill (app/Sources/FreefallClient/UI/BuddyViews.swift,
https://github.com/walidboulanouar/freefall, MIT License, Copyright (c) 2026 Freefall contributors), without its
countdown. Drawn in Samantha's own look (brand.py). AppKit only on the main thread: show()/hide() hand the work to
it, like marker.py; without a running main loop (tests, headless) nothing is drawn.

Coordinates: targets come in Accessibility coordinates (origin top-left of the main screen, y down), the panel is
placed in Cocoa coordinates (origin bottom-left of the main screen, y up).
"""

from __future__ import annotations

import re

HEIGHT = 34.0
PAD = 10.0          # inside the capsule, left and right
GAP = 8.0           # between the pill and its target
TAIL = 6.0          # the little point toward the target
BUTTON_W = {"Cancel": 62.0, "Yes": 46.0}
BUTTON_H = 24.0
SPACING = 8.0
MARGIN = 6.0        # kept free at the screen's edges
MAX_TEXT = 34       # characters of the summary

_panel: list = []
_current: list = [None]   # the answer callback of the pill on screen


# -- pure logic (tested) ---------------------------------------------------------------------------------------
def _pretty_key(combo: str) -> str:
    names = {"cmd": "⌘", "shift": "⇧", "option": "⌥", "ctrl": "⌃", "return": "Return", "enter": "Enter",
             "delete": "Delete", "backspace": "Delete", "escape": "Esc", "tab": "Tab", "space": "Space"}
    parts = [p for p in re.split(r"\s*\+\s*", combo.strip().lower()) if p]
    order = ["ctrl", "control", "option", "alt", "shift", "cmd", "command"]  # macOS menus: ⌃⌥⇧⌘
    mods = "".join(names.get(p, p) for p in sorted(parts[:-1], key=lambda m: order.index(m) if m in order else 9))
    key = parts[-1] if parts else ""
    key = names.get(key, key.upper() if len(key) == 1 else key.capitalize())
    return mods + key


def summary(tool: str, inp: dict, label: str = "") -> str:
    """What the pill says: "Press Send", "Press ⌘Return", "Choose Delete"."""
    inp = inp or {}
    label = re.sub(r"\s+", " ", label or "").strip()
    if tool == "ui_key":
        text = "Press " + _pretty_key(str(inp.get("keys") or ""))
    elif tool == "ui_menu":
        text = "Choose " + str(inp.get("path") or "").split(">")[-1].strip()
    elif tool == "ui_draw":
        text = "Draw on " + label if label else "Draw here"
    elif tool == "ui_click_xy":
        text = "Click " + label if label else "Click here"
    else:
        text = "Press " + label if label else "Press this"
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1].rstrip() + "…"


def layout(text_w: float) -> dict:
    """Sizes and button rectangles inside the pill (x from the left, Cocoa y from the bottom of the capsule)."""
    x = PAD + 10 + SPACING                     # the accent dot, then the text
    text_x = x
    x += text_w + SPACING * 1.5
    buttons = {}
    for name in ("Cancel", "Yes"):
        w = BUTTON_W[name]
        buttons[name] = (x, (HEIGHT - BUTTON_H) / 2, w, BUTTON_H)
        x += w + 4
    return {"width": x - 4 + PAD, "text_x": text_x, "buttons": buttons}


def hit(layout_: dict, x: float, y: float) -> str | None:
    """Which button a click at (x, y) in the capsule's own coordinates is on: "Cancel", "Yes" or None."""
    for name, (bx, by, bw, bh) in layout_["buttons"].items():
        if bx - 3 <= x <= bx + bw + 3 and by - 4 <= y <= by + bh + 4:
            return name
    return None


def screens_topleft(frames, primary_h: float) -> list[tuple[float, float, float, float]]:
    """Cocoa screen frames ((x, y), (w, h)) -> (x, top, w, h) in Accessibility coordinates."""
    out = []
    for (x, y), (w, h) in frames:
        out.append((x, primary_h - (y + h), w, h))
    return out


def place(target, width: float, screens, height: float = HEIGHT, window=None) -> tuple[float, float, bool]:
    """Top-left corner (Accessibility coordinates) of a pill `width` wide for target (x, y, w, h), and whether it
    sits above the target (else below). Centred on the target, above it when there's room, below when there isn't;
    inside the target's window (x, y, w, h) when given, and never off the screen's edges."""
    from . import fit

    tx, ty, tw, th = (float(v) for v in target)
    cx, cy = tx + tw / 2, ty + th / 2
    scr = next((s for s in screens if s[0] <= cx < s[0] + s[2] and s[1] <= cy < s[1] + s[3]),
               screens[0] if screens else (0.0, 0.0, 1e5, 1e5))
    full = height + TAIL
    _, top, _, bottom = fit.area(scr, window, MARGIN)
    above = ty - GAP - full >= top
    if not above and ty + th + GAP + full > bottom:  # no room in the window either way: the screen's room decides
        above = ty - GAP - full >= fit.area(scr, None, MARGIN)[1]
    y = ty - GAP - full if above else ty + th + GAP
    x, _, _, _ = fit.clamp(cx - width / 2, y, width, full, scr, window, MARGIN)
    # up and down: inside the window when that side has room, else only on the screen (never over the target)
    fits = y >= top and y + full <= bottom
    _, y, _, _ = fit.clamp(x, y, width, full, scr, window if fits else None, MARGIN)
    return x, y, above


def cocoa_frame(x: float, y: float, width: float, primary_h: float, height: float = HEIGHT + TAIL):
    """The panel frame (Cocoa) for a top-left corner in Accessibility coordinates."""
    return x, primary_h - y - height, width, height


# -- drawing (main thread only) --------------------------------------------------------------------------------
def _make():
    from AppKit import (NSBackingStoreBuffered, NSBezierPath, NSColor, NSPanel, NSStatusWindowLevel, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel, NSFontAttributeName, NSForegroundColorAttributeName)
    from Foundation import NSMakePoint, NSMakeRect, NSString

    from . import brand

    class SamPillView(NSView):
        text = ""
        lay = None
        above = True
        tail_x = 20.0
        pressed = None

        def acceptsFirstMouse_(self, event):
            return True

        def isFlipped(self):
            return False

        def drawRect_(self, rect):
            b = self.bounds()
            w = b.size.width
            base = TAIL if self.above else 0.0      # the capsule's bottom (the tail is under it when above)
            cap = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0.5, base + 0.5, w - 1, HEIGHT - 1), HEIGHT / 2, HEIGHT / 2)
            tail = NSBezierPath.bezierPath()
            tx = min(max(self.tail_x, HEIGHT / 2), w - HEIGHT / 2)
            if self.above:
                tail.moveToPoint_(NSMakePoint(tx - TAIL, TAIL + 1))
                tail.lineToPoint_(NSMakePoint(tx, 0.5))
                tail.lineToPoint_(NSMakePoint(tx + TAIL, TAIL + 1))
            else:
                tail.moveToPoint_(NSMakePoint(tx - TAIL, HEIGHT - 1))
                tail.lineToPoint_(NSMakePoint(tx, HEIGHT + TAIL - 0.5))
                tail.lineToPoint_(NSMakePoint(tx + TAIL, HEIGHT - 1))
            tail.closePath()
            brand.color("card", 0.97).setFill()
            cap.fill()
            tail.fill()
            cap.setLineWidth_(1.0)
            brand.color("waiting", 0.9).setStroke()      # waiting for the user: the same colour as the card's dot
            cap.stroke()
            brand.color("waiting").setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(PAD, base + HEIGHT / 2 - 4, 8, 8)).fill()
            f = brand.font(13, "medium")
            attrs = {NSFontAttributeName: f, NSForegroundColorAttributeName: brand.color("text")}
            s = NSString.stringWithString_(self.text)
            th = s.sizeWithAttributes_(attrs).height
            s.drawAtPoint_withAttributes_(NSMakePoint(self.lay["text_x"], base + (HEIGHT - th) / 2), attrs)
            for name, (bx, by, bw, bh) in self.lay["buttons"].items():
                r = NSMakeRect(bx, base + by, bw, bh)
                p = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, bh / 2, bh / 2)
                yes = name == "Yes"
                a = 1.0 if self.pressed != name else 0.7
                (brand.color("accent", a) if yes else brand.color("strip", a)).setFill()
                p.fill()
                if not yes:
                    brand.color("button_border").setStroke()
                    p.setLineWidth_(1.0)
                    p.stroke()
                fa = {NSFontAttributeName: brand.font(12, "semibold" if yes else "medium"),
                      NSForegroundColorAttributeName: brand.color("on_accent" if yes else "button_text")}
                t = NSString.stringWithString_(name)
                sz = t.sizeWithAttributes_(fa)
                t.drawAtPoint_withAttributes_(NSMakePoint(bx + (bw - sz.width) / 2, base + by + (bh - sz.height) / 2),
                                              fa)

        def mouseDown_(self, event):
            self.pressed = _which(self, event)
            self.setNeedsDisplay_(True)

        def mouseUp_(self, event):
            which = _which(self, event)
            pressed, self.pressed = self.pressed, None
            self.setNeedsDisplay_(True)
            if which and which == pressed:
                _answer(which == "Yes")

    win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 200, HEIGHT + TAIL), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(True)
    win.setIgnoresMouseEvents_(False)      # its buttons take clicks, without taking focus from the user's app
    win.setBecomesKeyOnlyIfNeeded_(True)
    win.setLevel_(NSStatusWindowLevel)
    win.setHidesOnDeactivate_(False)
    win.setReleasedWhenClosed_(False)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
                               | NSWindowCollectionBehaviorStationary)
    win.setContentView_(SamPillView.alloc().initWithFrame_(NSMakeRect(0, 0, 200, HEIGHT + TAIL)))
    return win


def _which(view, event):
    """The button under a mouse event in the pill view (a plain function: PyObjC reads methods as selectors)."""
    p = view.convertPoint_fromView_(event.locationInWindow(), None)
    return hit(view.lay, p.x, p.y - (TAIL if view.above else 0.0))


def _answer(yes: bool) -> None:
    cb, _current[0] = _current[0], None
    _hide_main()
    if cb is not None:
        cb(yes)


def _show_main(target, text: str, on_answer) -> None:
    from AppKit import NSFontAttributeName, NSScreen
    from Foundation import NSString

    from . import brand

    if not _panel:
        _panel.append(_make())
    win = _panel[0]
    view = win.contentView()
    tw = NSString.stringWithString_(text).sizeWithAttributes_({NSFontAttributeName: brand.font(13, "medium")}).width
    lay = layout(tw)
    screens = NSScreen.screens()
    primary_h = screens[0].frame().size.height
    tl = screens_topleft([((s.frame().origin.x, s.frame().origin.y), (s.frame().size.width, s.frame().size.height))
                          for s in screens], primary_h)
    from . import fit

    win_rect = fit.window_at((float(target[0]) + float(target[2]) / 2, float(target[1]) + float(target[3]) / 2))
    x, y, above = place(target, lay["width"], tl, window=win_rect)
    fx, fy, fw, fh = cocoa_frame(x, y, lay["width"], primary_h)
    view.text, view.lay, view.above = text, lay, above
    view.tail_x = float(target[0]) + float(target[2]) / 2 - x
    win.setFrame_display_(((fx, fy), (fw, fh)), False)
    view.setFrame_(((0, 0), (fw, fh)))
    view.setNeedsDisplay_(True)
    _current[0] = on_answer
    win.setAlphaValue_(1.0)
    win.orderFrontRegardless()


def _hide_main() -> None:
    _current[0] = None
    if _panel:
        _panel[0].orderOut_(None)


def _show_swift(target, text: str, on_answer) -> None:
    """Placed here (main thread: screens, text width), drawn by the Swift UI (scripts/app/ui/Overlays.swift)."""
    from AppKit import NSFontAttributeName, NSScreen
    from Foundation import NSString

    from . import brand, fit, ui_bridge

    tw = NSString.stringWithString_(text).sizeWithAttributes_({NSFontAttributeName: brand.font(13, "medium")}).width
    lay = layout(tw)
    screens = NSScreen.screens()
    primary_h = screens[0].frame().size.height
    tl = screens_topleft([((s.frame().origin.x, s.frame().origin.y), (s.frame().size.width, s.frame().size.height))
                          for s in screens], primary_h)
    win_rect = fit.window_at((float(target[0]) + float(target[2]) / 2, float(target[1]) + float(target[3]) / 2))
    x, y, above = place(target, lay["width"], tl, window=win_rect)
    _pill_id[0] += 1
    _current[0] = on_answer
    ui_bridge.send({"t": "pill", "id": _pill_id[0], "text": text, "above": above, "text_x": lay["text_x"],
                    "tail_x": float(target[0]) + float(target[2]) / 2 - x,
                    "buttons": [[n, list(r)] for n, r in lay["buttons"].items()],
                    "frame": list(cocoa_frame(x, y, lay["width"], primary_h)), "event": "pill"})


_pill_id = [0]


def swift_answer(msg: dict) -> None:
    """The Swift pill's Yes / Cancel."""
    if int(msg.get("id", 0)) != _pill_id[0]:
        return
    cb, _current[0] = _current[0], None
    if cb is not None:
        cb(bool(msg.get("yes")))


def show(target, text: str, on_answer) -> None:
    """Show the pill at target (x, y, w, h in Accessibility coordinates); on_answer(yes) runs on a button press
    (main thread). From any thread."""
    try:
        from PyObjCTools import AppHelper

        from . import ui_bridge

        if ui_bridge.active():
            AppHelper.callAfter(_show_swift, tuple(float(v) for v in target), str(text), on_answer)
            return
        AppHelper.callAfter(_show_main, tuple(float(v) for v in target), str(text), on_answer)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] pill: {e!r}", flush=True)


def hide() -> None:
    """Close the pill (the question was answered some other way). From any thread."""
    from . import ui_bridge

    if ui_bridge.active():
        _current[0] = None
        ui_bridge.send({"t": "pill_hide"})
        return
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_hide_main)
    except Exception as e:  # noqa: BLE001
        print(f"[ui] pill: {e!r}", flush=True)
