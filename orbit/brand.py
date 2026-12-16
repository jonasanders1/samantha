"""Orbit's look: colours, fonts and the "Drifting rings" logo, used by every window and the menu bar.
AppKit drawing; call from the main thread (or before the app runs)."""
from __future__ import annotations

from pathlib import Path

NAME = "Orbit"

COLORS = {
    "bg": "#121216", "card": "#1d1d22", "border": "#2d2c34", "strip": "#26252b",
    "text": "#ffffff", "text2": "#f2f0ec", "secondary": "#c9c5be", "secondary2": "#b9b5ae", "hint": "#a29e97",
    "code_bg": "#15151a", "code": "#ffc9a0", "accent": "#ff7a1a", "on_accent": "#16141f",
    "waiting": "#f0a77e", "done": "#7cc49a", "idle": "#6b6873", "button_border": "#3a3942", "button_text": "#e6e3dd",
    "failed": "#e5847a",
}

# Logo "Drifting rings" in a 64x64 box (y down, as in docs/assets/logo.svg): three rings drifting toward the lower
# right and a small moon. (cx, cy, r); rings are stroked RING_W wide, the moon is filled.
RINGS = [(32.0, 32.0, 27.0), (37.66, 37.66, 19.0), (43.3, 43.3, 11.0)]
MOON = (24.2, 24.2, 3.5)
RING_W = 2.5
MENU_RING_W = 4.0  # thicker in the 18 pt menu bar icon so it doesn't turn into hairlines

# The level meters (companion, screenshots) still use five bars in a 64x64 box: (x, y, height), 5 wide.
BARS = [(11.5, 24, 16), (20.5, 17, 30), (29.5, 12, 40), (38.5, 19, 26), (47.5, 27, 10)]
BAR_W, BAR_R = 5.0, 2.5


def color(name_or_hex: str, alpha: float = 1.0):
    from AppKit import NSColor

    h = COLORS.get(name_or_hex, name_or_hex).lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def cg(name_or_hex: str, alpha: float = 1.0):
    return color(name_or_hex, alpha).CGColor()


def font(size: float, weight: str = "regular"):
    """Inter if it is installed, else the system font (SF Pro)."""
    from AppKit import NSFont, NSFontWeightMedium, NSFontWeightRegular, NSFontWeightSemibold

    names = {"regular": "Inter-Regular", "medium": "Inter-Medium", "semibold": "Inter-SemiBold"}
    f = NSFont.fontWithName_size_(names.get(weight, "Inter-Regular"), size)
    if f is not None:
        return f
    w = {"regular": NSFontWeightRegular, "medium": NSFontWeightMedium, "semibold": NSFontWeightSemibold}[weight]
    return NSFont.systemFontOfSize_weight_(size, w)


def mono(size: float = 12):
    from AppKit import NSFont, NSFontWeightRegular

    return NSFont.fontWithName_size_("JetBrainsMono-Regular", size) or \
        NSFont.monospacedSystemFontOfSize_weight_(size, NSFontWeightRegular)


def bar_heights(level: float | None = None, phase: float = 0.0) -> list[tuple[float, float]]:
    """(y, height) per bar. level None = the logo as drawn; 0..1 = bars moving with the voice."""
    if level is None:
        return [(y, h) for _, y, h in BARS]
    import math

    out = []
    for i, (_, y, h) in enumerate(BARS):
        wobble = 0.75 + 0.25 * math.sin(phase + i * 1.3)
        k = 0.3 + 0.7 * min(1.0, level) * wobble
        nh = max(BAR_W, h * k)
        out.append((32 - nh / 2, nh))
    return out


def rings(level: float | None = None, phase: float = 0.0):
    """(rings, moon) in the 64 box. level None = the logo as drawn; 0..1 = the rings drift apart and back with the
    voice and the moon swings around the outer ring."""
    if level is None:
        return list(RINGS), MOON
    import math

    k = min(1.0, max(0.0, level))
    out = [RINGS[0]]
    cx0, cy0, _ = RINGS[0]
    for i, (cx, cy, r) in enumerate(RINGS[1:], 1):
        d = 1.0 + 0.6 * k * math.sin(phase + i * 1.7)  # how far along the diagonal this ring sits
        far = math.hypot(cx - cx0, cy - cy0)
        d = min(d, (RINGS[0][2] - r) / far)  # never past the outer ring
        out.append((cx0 + (cx - cx0) * d, cy0 + (cy - cy0) * d, r))
    mx, my, mr = MOON
    dist = math.hypot(mx - cx0, my - cy0)
    ang = math.atan2(my - cy0, mx - cx0) + 0.7 * k * math.sin(phase * 0.8)
    return out, (cx0 + dist * math.cos(ang), cy0 + dist * math.sin(ang), mr)


def draw_rings(size: float, ink, level: float | None = None, phase: float = 0.0, inset: float = 0.0,
               width: float = RING_W, x0: float = 0.0, y0: float = 0.0) -> None:
    """Draw the logo into the current graphics context, scaled from 64 to `size` (y flipped for AppKit)."""
    from AppKit import NSBezierPath, NSMakeRect

    s = (size - 2 * inset) / 64.0
    ox, oy = x0 + inset, y0 + inset
    rs, (mx, my, mr) = rings(level, phase)
    ink.setStroke()
    ink.setFill()
    for cx, cy, r in rs:
        p = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(ox + (cx - r) * s, oy + (64 - cy - r) * s, 2 * r * s, 2 * r * s))
        p.setLineWidth_(width * s)
        p.stroke()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(ox + (mx - mr) * s, oy + (64 - my - mr) * s, 2 * mr * s,
                                                      2 * mr * s)).fill()


def draw_bars(size: float, fill, heights=None, inset: float = 0.0) -> None:
    """The logo in a square of `size` (kept under its old name for the callers)."""
    draw_rings(size, fill, inset=inset + size * 0.03)


def logo_image(size: float = 28, tile: bool = True):
    """The logo as an NSImage: orange rings, optionally on the dark rounded tile."""
    from AppKit import NSBezierPath, NSImage, NSMakeRect, NSMakeSize

    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.lockFocus()
    if tile:
        color("bg").setFill()
        r = size * 0.225
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, size, size), r, r).fill()
    draw_rings(size, color("accent"), inset=size * 0.14 if tile else size * 0.03)
    img.unlockFocus()
    return img


def menu_heights(level: float | None = None, phase: float = 0.0) -> list[float]:
    """Bar heights 0..1 for the level meters: the bars' shape when still, moving with the voice/work otherwise."""
    return [h / 40.0 for _, h in bar_heights(level, phase)]


def menubar_image(level: float | None = None, phase: float = 0.0, dot: str | None = None, style: str = "rings"):
    """18 x 18 pt template image (macOS tints it for light/dark menu bars): the rings, drifting with `level`.
    With `dot`, a coloured dot is added and the image is not a template."""
    from AppKit import NSBezierPath, NSColor, NSImage, NSMakeRect, NSMakeSize

    base = 18
    w = base + (7 if dot else 0)
    img = NSImage.alloc().initWithSize_(NSMakeSize(w, 18))
    img.lockFocus()
    ink = NSColor.labelColor() if dot else NSColor.blackColor()
    draw_rings(18, ink, level, phase, inset=0.6, width=MENU_RING_W)
    if dot:
        color(dot).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(base + 1.5, 6, 6, 6)).fill()
    img.unlockFocus()
    img.setTemplate_(dot is None)
    return img


def write_png(img, path: Path, px: int) -> None:
    from AppKit import NSBitmapImageRep, NSGraphicsContext, NSMakeRect, NSPNGFileType

    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    img.drawInRect_(NSMakeRect(0, 0, px, px))
    NSGraphicsContext.restoreGraphicsState()
    path.write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, {})))


def write_icns(out: Path) -> Path:
    """App icon (orange rings on the dark tile) at every size macOS uses."""
    import subprocess
    import tempfile

    d = Path(tempfile.mkdtemp()) / "Orbit.iconset"
    d.mkdir()
    for pt in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = pt * scale
            name = f"icon_{pt}x{pt}{'@2x' if scale == 2 else ''}.png"
            # macOS app icons sit in a grid: the tile is ~80% of the canvas.
            from AppKit import NSImage, NSMakeRect, NSMakeSize

            canvas = NSImage.alloc().initWithSize_(NSMakeSize(px, px))
            canvas.lockFocus()
            tile = logo_image(px * 0.8)
            tile.drawInRect_(NSMakeRect(px * 0.1, px * 0.1, px * 0.8, px * 0.8))
            canvas.unlockFocus()
            write_png(canvas, d / name, px)
    subprocess.run(["iconutil", "-c", "icns", str(d), "-o", str(out)], check=True)
    return out
