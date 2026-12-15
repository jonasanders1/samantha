"""Render the live window's states with test data to samples/ui/live-*.png (never shown on screen)."""
import sys
import time
from pathlib import Path

from AppKit import NSApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samantha.live import LiveFeed  # noqa: E402
from samantha.live_panel import LivePanel  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "samples" / "ui"
OUT.mkdir(parents=True, exist_ok=True)
NSApplication.sharedApplication()
lp = LivePanel()
lp._fade = lambda show: None  # keep it off screen
lp.visible = True
feed = LiveFeed(on_change=lp.show)


def shot(name, level=0.0, steps=12):
    import random
    random.seed(4)
    for _ in range(steps):
        lp.tick(level * random.uniform(0.2, 1.6))
    lp.snapshot(OUT / f"live-{name}.png")
    print("saved", name)


feed.listening()
feed.state.started = time.time() - 7
feed.partial("Make a playlist with some calm")
feed.partial("Make a playlist with some calm piano for working, and put it")
lp.show(feed.state)
shot("1-listening", level=0.05)
feed.heard("Make a playlist with some calm piano for working, and put it on.")
feed.tool("mcp__spotify__spotify_playlist")
shot("2-thinking")
feed.sentence("Done. I made “Calm piano for work” with 25 songs and it's playing now.")
feed.sentence("Want me to add it to your favourites?")
shot("3-responding")
feed.done()
shot("4-done")
feed.listening()
feed.heard("Send Per the notes from today's meeting.")
feed.waiting("Should I send Per an email with today's meeting notes?")
shot("5-needs-ok")
feed.listening()
feed.state.started = time.time() - 74
long = ("Okay so for the Acme deck I want the cover to be black with the logo in the middle, then a slide about "
        "the team, then one about the market where we compare the three biggest competitors on price and on how "
        "fast they ship, and after that the plan for the next six months with the hiring and the budget broken "
        "down per quarter so it's easy to")
feed.partial(long[:-40])
feed.partial(long)
lp.show(feed.state)
shot("6-long-listening", level=0.12)

# Typing to her (Cmd+Shift+Space): the "You" line becomes a text field.
feed.done()
lp.state.finished = 0
lp.typing = True
lp.win.typing = True
lp.input.setStringValue_("Ring Per på 41 22 33 44")
lp._layout()
lp.snapshot(OUT / "live-7-typing.png")
print("saved 7-typing")
