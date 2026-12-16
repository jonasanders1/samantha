"""Render the Freefall-inspired UI pieces off screen, over a made-up app window, for review before shipping:

    .venv/bin/python scripts/freefall_ui_samples.py      -> samples/ui/freefall/*.png

The confirmation pill, each Guide drawing (box, circle, arrow with a label, numbered steps, answer card) and each
companion state. Nothing is shown on screen and Samantha isn't touched. The window is drawn here (no real app, no
personal data).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "samples" / "ui" / "freefall"
W, H = 980.0, 620.0
SCREEN = [(0.0, 0.0, W, H)]

SIDEBAR = ["Wi-Fi", "Bluetooth", "Network", "Notifications", "Sound", "Focus", "Screen Time", "General",
           "Appearance", "Accessibility", "Control Centre", "Desktop & Dock", "Displays", "Wallpaper", "Battery"]
WIN = (60.0, 40.0, 860.0, 540.0)


def rects() -> dict:
    """The made-up window's controls (Accessibility points), like a ui_look would give."""
    x, y, w, h = WIN
    out = {}
    for i, name in enumerate(SIDEBAR):
        out[name] = (x + 12, y + 64 + i * 30, 196, 26)
    cx = x + 236
    out["Bluetooth toggle"] = (x + w - 74, y + 92, 42, 24)
    out["Devices header"] = (cx + 16, y + 150, 300, 20)
    out["AirPods"] = (cx + 16, y + 180, w - 268, 40)
    out["Connect"] = (x + w - 128, y + 188, 90, 24)
    out["Advanced…"] = (x + w - 128, y + h - 52, 100, 26)
    return out


def draw_window() -> None:
    from AppKit import NSBezierPath, NSColor, NSFontAttributeName, NSForegroundColorAttributeName, NSMakeRect
    from Foundation import NSString

    def rgb(r, g, b, a=1.0):
        return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)

    def text(s, x, y, size=13, color=(30, 30, 30), bold=False):
        from AppKit import NSFont

        f = NSFont.systemFontOfSize_weight_(size, 0.3 if bold else 0.0)
        NSString.stringWithString_(s).drawAtPoint_withAttributes_(
            (x, y), {NSFontAttributeName: f, NSForegroundColorAttributeName: rgb(*color)})

    # desktop
    grad_top, grad_bottom = rgb(92, 120, 168), rgb(156, 132, 180)
    from AppKit import NSGradient

    NSGradient.alloc().initWithStartingColor_endingColor_(grad_top, grad_bottom).drawInRect_angle_(
        NSMakeRect(0, 0, W, H), 90)
    x, y, w, h = WIN
    win = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), 12, 12)
    rgb(250, 250, 250).setFill()
    win.fill()
    side = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, 220, h), 12, 12)
    rgb(236, 234, 240).setFill()
    side.fill()
    rgb(236, 234, 240).setFill()
    NSBezierPath.fillRect_(NSMakeRect(x + 200, y, 20, h))
    for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        rgb(*c).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 16 + i * 20, y + 16, 12, 12)).fill()
    r = rects()
    for name in SIDEBAR:
        rx, ry, rw, rh = r[name]
        if name == "Bluetooth":
            rgb(0, 122, 255, 0.16).setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(rx, ry, rw, rh), 6, 6).fill()
        rgb(120, 120, 128).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(rx + 8, ry + 5, 16, 16), 4, 4).fill()
        text(name, rx + 32, ry + 4)
    cx = x + 236
    text("Bluetooth", cx + 16, y + 24, 20, bold=True)
    box = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(cx + 16, y + 78, w - 268, 52), 10, 10)
    rgb(255, 255, 255).setFill()
    box.fill()
    rgb(225, 225, 230).setStroke()
    box.stroke()
    text("Bluetooth", cx + 30, y + 95)
    tx, ty, tw, th = r["Bluetooth toggle"]
    rgb(200, 200, 205).setFill()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(tx, ty, tw, th), 12, 12).fill()
    rgb(255, 255, 255).setFill()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(tx + 2, ty + 2, 20, 20)).fill()
    text("My Devices", cx + 16, y + 152, 12, (110, 110, 118), bold=True)
    ax, ay, aw, ah = r["AirPods"]
    row = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(ax, ay, aw, ah), 10, 10)
    rgb(255, 255, 255).setFill()
    row.fill()
    rgb(225, 225, 230).setStroke()
    row.stroke()
    text("Headphones", ax + 14, ay + 11)
    bx, by, bw, bh = r["Connect"]
    rgb(235, 235, 240).setFill()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(bx, by, bw, bh), 6, 6).fill()
    text("Connect", bx + 20, by + 4)
    bx, by, bw, bh = r["Advanced…"]
    rgb(235, 235, 240).setFill()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(bx, by, bw, bh), 6, 6).fill()
    text("Advanced…", bx + 14, by + 5)


def render(path: Path, paint, size=(W, H)) -> None:
    import Quartz as Q
    from AppKit import NSBitmapImageRep, NSGraphicsContext, NSPNGFileType

    w, h = size
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, int(w * 2), int(h * 2), 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0)
    rep.setSize_((w, h))
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    cg = ctx.CGContext()
    Q.CGContextTranslateCTM(cg, 0, h)  # the context is already at 2x (rep.setSize_)
    Q.CGContextScaleCTM(cg, 1, -1)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithCGContext_flipped_(cg, True))
    paint()
    NSGraphicsContext.restoreGraphicsState()
    path.write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, {})))
    print(path.relative_to(ROOT))


def guide_scene(lines, controls):
    from samantha import guide, guide_overlay

    r = rects()

    def paint():
        draw_window()
        placed = []
        for line, control in zip(lines, controls):
            placed.append(guide.place(guide.parse(line), r[control] if control else None, SCREEN, window=WIN))
        guide_overlay.draw_all(placed, 0, 0)
    return paint


def companion_scene(state, text="", at=None, trail=False, pointer=(520, 300)):
    from samantha import companion as C

    r = rects()

    def paint():
        draw_window()
        m = C.Model()
        if at:
            m.set_state("thinking", 0.0, pointer=pointer, screen=SCREEN[0])
            m.work_at(at, 1.0, window=WIN)
            t = 1.0 + (m.flight.duration * 0.55 if trail else m.flight.duration + 0.01)
            if state != "working":
                m.set_state(state, t, text=text)
                t += 0.6 if state == "error" else 0.05
        else:
            m.set_state(state, 0.0, text=text, pointer=pointer, screen=SCREEN[0])
            t = 0.05
        f = m.frame(t)
        if pointer and state in ("listening", "thinking"):
            _pointer(pointer)
        C.draw_mark(f["point"], f["state"], f["text"], 0, 0, phase=0.6, trail=f["trail"], right=W,
                    window=f.get("window"))
    del r
    return paint


def _pointer(p) -> None:
    from AppKit import NSBezierPath, NSColor, NSMakePoint

    x, y = p
    path = NSBezierPath.bezierPath()
    for dx, dy in ((0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12)):
        (path.moveToPoint_ if (dx, dy) == (0, 0) else path.lineToPoint_)(NSMakePoint(x + dx, y + dy))
    path.closePath()
    NSColor.blackColor().setFill()
    path.fill()
    NSColor.whiteColor().setStroke()
    path.setLineWidth_(1.2)
    path.stroke()


def pill_scene(target, text):
    from samantha import pill

    def paint():
        from AppKit import NSFontAttributeName
        from Foundation import NSString

        from samantha import brand

        draw_window()
        tw = NSString.stringWithString_(text).sizeWithAttributes_({NSFontAttributeName: brand.font(13, "medium")}
                                                                   ).width
        lay = pill.layout(tw)
        x, y, above = pill.place(target, lay["width"], SCREEN, window=WIN)
        # the pill's own view draws in Cocoa coordinates: draw it into a small image and place that
        img = _pill_image(text, lay, above, target[0] + target[2] / 2 - x)
        img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            ((x, y), (lay["width"], pill.HEIGHT + pill.TAIL)), ((0, 0), (0, 0)), 2, 1.0, True, None)
    return paint


def _pill_image(text, lay, above, tail_x):
    from AppKit import NSApplication, NSImage

    from samantha import pill

    NSApplication.sharedApplication()
    if not pill._panel:
        pill._panel.append(pill._make())
    v = pill._panel[0].contentView()
    v.setFrame_(((0, 0), (lay["width"], pill.HEIGHT + pill.TAIL)))
    v.text, v.lay, v.above, v.tail_x = text, lay, above, tail_x
    rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
    v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)
    img = NSImage.alloc().initWithSize_(v.bounds().size)
    img.addRepresentation_(rep)
    return img


def main() -> None:
    from AppKit import NSApplication

    NSApplication.sharedApplication()
    OUT.mkdir(parents=True, exist_ok=True)
    r = rects()
    render(OUT / "pill-press-send.png", pill_scene(r["Connect"], "Press Connect"))
    render(OUT / "pill-press-return.png", pill_scene(r["AirPods"], "Press ⌘Return"))
    render(OUT / "guide-highlight.png", guide_scene(['box #1 "Turn Bluetooth on here"'], ["Bluetooth toggle"]))
    render(OUT / "guide-circle.png", guide_scene(['circle #1 "Your headphones"'], ["Connect"]))
    render(OUT / "guide-point-label.png", guide_scene(['arrow #1 "Click Advanced…"'], ["Advanced…"]))
    render(OUT / "guide-steps.png", guide_scene(
        ['step 1 #1 "Open Bluetooth"', 'step 2 #2 "Turn it on"', 'step 3 #3 "Connect"'],
        ["Bluetooth", "Bluetooth toggle", "Connect"]))
    render(OUT / "guide-answer-card.png", guide_scene(
        ['box #1', 'card #1 "Turn on the Bluetooth switch, then press Connect next to your headphones.\\n'
         'They show up under My Devices once they are paired."'], ["Bluetooth toggle", "Bluetooth toggle"]))
    render(OUT / "guide-colors-keep.png", guide_scene(
        ['box #1 color=green "On"', 'arrow #2 color=orange "Then this" keep'], ["Bluetooth toggle", "Connect"]))
    render(OUT / "companion-listening.png", companion_scene("listening"))
    render(OUT / "companion-thinking.png", companion_scene("thinking"))
    render(OUT / "companion-working-flight.png", companion_scene("working", at=(818, 200), trail=True))
    render(OUT / "companion-working.png", companion_scene("working", at=(818, 200)))
    render(OUT / "companion-paused.png", companion_scene("paused", "You took over", at=(818, 200)))
    render(OUT / "companion-error.png", companion_scene("error", "That step didn't work", at=(818, 200)))
    render(OUT / "companion-done.png", companion_scene("done", at=(818, 200)))


if __name__ == "__main__":
    main()
