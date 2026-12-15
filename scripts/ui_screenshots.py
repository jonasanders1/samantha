"""Render Samantha's windows with test data to samples/ui/*.png (nothing is shown, sent or run)."""
import sys
from pathlib import Path

from AppKit import (NSApplication, NSBezierPath, NSBitmapImageRep, NSGraphicsContext, NSImage, NSMakeRect,
                    NSMakeSize, NSPNGFileType)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samantha import brand  # noqa: E402
from samantha.panel import Panel  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "samples" / "ui"
OUT.mkdir(parents=True, exist_ok=True)
NSApplication.sharedApplication()


def panel():
    p = Panel()
    p.win.setAlphaValue_(0.0)  # never visible
    return p


p = panel()
p.ask("The task Acme deck wants to add the title slide to the Paper deck. Is that okay?",
      'curl -s -X POST http://127.0.0.1:29979/mcp -H "Content-Type: application/json" \\\n'
      "  -d '{\"method\":\"tools/call\",\"params\":{\"name\":\"add_slide\",\"arguments\":{\"deck\":\"Acme pitch\",\"index\":1}}}'",
      lambda yes: None, sentence="It talks to the Paper app on your Mac to write the first slide.")
p.snapshot(OUT / "confirm.png")
p.expanded = True
p.render()
p.snapshot(OUT / "confirm-expanded.png")
p.hide()

p = panel()
p.set_tasks([{"name": "Acme deck", "status": "running", "seconds": 134, "cost": 0.21,
              "detail": "Reading the Acme repo's brand files"},
             {"name": "Globex fix", "status": "running", "seconds": 41, "cost": 0.06, "detail": "Running the tests"}])
p.info("Acme deck is done",
       "The Acme deck now matches the brand in your repo: off-white slides, a black cover and Hanken Grotesk. "
       "You still need to fill in the meeting date, your sales plan and how much time you can give it; they're "
       "marked in green on slides 4 and 6.")
p.snapshot(OUT / "tasks-and-result.png")

# The type box: typing to her instead of talking.
from samantha.type_box import TypeBox  # noqa: E402

tb = TypeBox(on_send=lambda text: None)
tb.win.setAlphaValue_(0.0)
tb.field.setStringValue_("Ring Per på 41 22 33 44")
tb._build()
tb.snapshot(OUT / "type-box.png")
tb.field.setStringValue_("")
tb.show("Waiting for your answer: Should I send Per an email with today's meeting notes?")
tb.snapshot(OUT / "type-box-answer.png")
tb.hide()

# Menu bar: the icon states on a dark menu strip.
W, H = 520, 120
img = NSImage.alloc().initWithSize_(NSMakeSize(W, H))
img.lockFocus()
brand.color("bg").setFill()
NSBezierPath.fillRect_(NSMakeRect(0, 0, W, H))
brand.color("strip").setFill()
NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(16, 60, W - 32, 40), 8, 8).fill()
from AppKit import NSColor, NSFontAttributeName, NSForegroundColorAttributeName, NSString  # noqa: E402

states = [("Idle", None, None), ("Listening", 0.9, None), ("Listening", 0.45, None), ("Thinking", 0.15, None),
          ("Needs your OK", None, "waiting")]
x = 40
for label, level, dot in states:
    bars = brand.bar_heights(level, phase=x / 30.0)
    # draw like the menu bar does in dark mode: white bars
    s = 22 / 64.0
    NSColor.whiteColor().setFill()
    for (bx, _, _), (y, h) in zip(brand.BARS, bars):
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x + bx * s, 69 + (64 - y - h) * s, 5 * s, h * s), 2.5 * s, 2.5 * s).fill()
    if dot:
        brand.color(dot).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 25, 77, 7, 7)).fill()
    NSString.stringWithString_(label).drawAtPoint_withAttributes_(
        (x - 6, 30), {NSFontAttributeName: brand.font(12), NSForegroundColorAttributeName: brand.color("secondary2")})
    x += 96
img.unlockFocus()
brand.write_png(img, OUT / "menubar.png", 0) if False else None
rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
    None, W * 2, H * 2, 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0)
rep.setSize_(NSMakeSize(W, H))
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
img.drawInRect_(NSMakeRect(0, 0, W, H))
NSGraphicsContext.restoreGraphicsState()
(OUT / "menubar.png").write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, {})))

brand.write_png(brand.logo_image(512), OUT / "app-icon.png", 512)
print("wrote", sorted(q.name for q in OUT.iterdir()))
