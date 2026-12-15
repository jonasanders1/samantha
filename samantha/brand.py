"""Samantha's look: colours, fonts and the "voice bars" logo, used by every window and the menu bar.
AppKit drawing; call from the main thread (or before the app runs)."""
from __future__ import annotations

from pathlib import Path

NAME = "Samantha"

COLORS = {
    "bg": "#121216", "card": "#1d1d22", "border": "#2d2c34", "strip": "#26252b",
    "text": "#ffffff", "text2": "#f2f0ec", "secondary": "#c9c5be", "secondary2": "#b9b5ae", "hint": "#a29e97",
    "code_bg": "#15151a", "code": "#d6d2ff", "accent": "#a89bff", "on_accent": "#16141f",
    "waiting": "#f0a77e", "done": "#7cc49a", "idle": "#6b6873", "button_border": "#3a3942", "button_text": "#e6e3dd",
    "failed": "#e5847a",
}

# Logo F "voice bars" in a 64x64 box: (x, y, height); every bar is 5 wide with rounded ends.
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


def draw_bars(size: float, fill, heights=None, inset: float = 0.0) -> None:
    """Draw the bars into the current graphics context, scaled from 64 to `size` (y flipped for AppKit)."""
    from AppKit import NSBezierPath, NSMakeRect

    s = (size - 2 * inset) / 64.0
    fill.setFill()
    for (x, _, _), (y, h) in zip(BARS, heights or bar_heights()):
        r = NSMakeRect(inset + x * s, inset + (64 - y - h) * s, BAR_W * s, h * s)
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, BAR_R * s, BAR_R * s).fill()


def logo_image(size: float = 28, tile: bool = True):
    """The logo as an NSImage: violet bars, optionally on the dark rounded tile."""
    from AppKit import NSBezierPath, NSImage, NSMakeRect, NSMakeSize

    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.lockFocus()
    if tile:
        color("bg").setFill()
        r = size * 0.225
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, size, size), r, r).fill()
        color("border").setStroke()
    draw_bars(size, color("accent"), inset=size * 0.08 if tile else 0)
    img.unlockFocus()
    return img


MENUBAR_STYLES = ("bars", "tile", "ring")


def _bold_bars(x0: float, y0: float, w: float, h: float, heights) -> None:
    """The five bars, thick and centred in the box (x0, y0, w, h), heights 0..1 of the box."""
    from AppKit import NSBezierPath, NSMakeRect

    n = len(heights)
    bw = w / (n + (n - 1) * 0.55)          # bar width, gap = 0.55 of a bar
    for i, k in enumerate(heights):
        bh = max(bw, h * k)
        r = NSMakeRect(x0 + i * bw * 1.55, y0 + (h - bh) / 2, bw, bh)
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, bw / 2, bw / 2).fill()


def menu_heights(level: float | None = None, phase: float = 0.0) -> list[float]:
    """Bar heights 0..1: the logo's shape when still, moving with the voice/work otherwise."""
    return [h / 40.0 for _, h in bar_heights(level, phase)]


def menubar_image(level: float | None = None, phase: float = 0.0, dot: str | None = None, style: str = "tile"):
    """22 x 18 pt template image (macOS tints it for light/dark menu bars), bold enough to sit next to other apps:
    'bars' the five bars thick and full height; 'tile' bars cut out of a filled rounded square; 'ring' bars in a
    filled circle. With `dot`, a coloured dot is added and the image is not a template."""
    from AppKit import NSBezierPath, NSColor, NSGraphicsContext, NSImage, NSMakeRect, NSMakeSize

    hs = menu_heights(level, phase)
    base = 22 if style == "bars" else 18
    w = base + (7 if dot else 0)
    img = NSImage.alloc().initWithSize_(NSMakeSize(w, 18))
    img.lockFocus()
    ink = NSColor.labelColor() if dot else NSColor.blackColor()
    ink.setFill()
    if style == "bars":
        _bold_bars(1.5, 1, 19, 16, hs)
    else:
        shape = (NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0.5, 0.5, 17, 17), 4.5, 4.5)
                 if style == "tile" else NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(0.5, 0.5, 17, 17)))
        shape.fill()
        ctx = NSGraphicsContext.currentContext()
        ctx.setCompositingOperation_(0)  # clear: the bars are holes in the shape
        box = (3.6, 3.5, 10.8, 11) if style == "tile" else (4.2, 4, 9.6, 10)
        _bold_bars(*box, hs)
        ctx.setCompositingOperation_(2)  # back to normal (source over)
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
    """App icon (violet bars on the dark tile) at every size macOS uses."""
    import subprocess
    import tempfile

    d = Path(tempfile.mkdtemp()) / "Samantha.iconset"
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
