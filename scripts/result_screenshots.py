"""Render the result card with real task reports to samples/ui/result-*.png (never shown on screen)."""
import sys
from pathlib import Path

from AppKit import NSApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samantha.panel import Panel  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "samples" / "ui"
NSApplication.sharedApplication()
for name, path in zip(sys.argv[1::2], sys.argv[2::2]):
    p = Panel()
    p.win.setAlphaValue_(0.0)
    p.info(name.split(":", 1)[1], Path(path).read_text())
    p.snapshot(OUT / f"result-{name.split(':', 1)[0]}.png")
    p.win.orderOut_(None)
    print("saved", name)
