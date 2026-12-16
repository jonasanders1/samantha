"""A stand-in brain for trying the Swift UI without starting Samantha: shows the live window and the cards with
sample content and saves PNGs of them. Run from a built app (dev only):

    SAMANTHA_BRAIN=samantha.ui_demo SAMANTHA_LOGFILE=/tmp/demo.log SAMANTHA_DEMO_OUT=/tmp/shots \\
        path/to/Samantha.app/Contents/MacOS/Samantha
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import swift_ui, ui_bridge
from .live import LiveState

OUT = Path(os.environ.get("SAMANTHA_DEMO_OUT", "/tmp/samantha-ui-demo"))
REPORT = """Garmin: you slept 7h 41m with a score of 84.
Details:
**You slept 7h 41m, score 84 (good)**

| Sleep | Score | Resting HR | HRV |
|---|---|---|---|
| 7h 41m | 84 · good | 48 bpm | 62 ms |

::stages Deep=1h 32m; Light=4h 41m; REM=1h 18m; Awake=10m

- Bedtime **23:12**, up at 06:53
- Deep sleep was above your 7-day average
- See https://connect.garmin.com/modern/sleep for the full night

| Day | Sleep | Score |
|---|---|---|
| 2026-12-14 | 6h 58m | 71 |
| 2026-12-15 | 7h 41m | 84 |
Sources:
- [Garmin Connect](https://connect.garmin.com)
"""


def snap(which: str, name: str) -> None:
    time.sleep(0.6)
    ui_bridge.send({"t": "snapshot", "which": which, "path": str(OUT / name)})
    time.sleep(0.3)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ui_bridge.start("swift")
    ui_bridge.send({"t": "state", "state": "ready"})
    live = swift_ui.SwiftLivePanel()
    panel = swift_ui.SwiftPanel()
    now = time.time()
    live.show(LiveState(mode="listening", you="Can you check how I slept last night and put the", stable_words=8,
                        started=now - 4))
    for _ in range(20):
        ui_bridge.send({"t": "level", "v": 0.03 + 0.03 * (_ % 3)})
        time.sleep(0.05)
    snap("live", "live_listening.png")
    live.show(LiveState(mode="thinking", you="Can you check how I slept last night", stable_words=7,
                        status="Checking Garmin…", effort="normal"))
    snap("live", "live_thinking.png")
    live.show(LiveState(mode="responding", you="Can you check how I slept last night", stable_words=7,
                        reply=["You slept 7 hours 41 minutes, with a score of 84.", "Deep sleep was above average."]))
    snap("live", "live_speaking.png")
    live.start_typing(lambda t: None)
    snap("live", "live_typing_empty.png")
    panel.ask("Send this email to Dana?", "To: dana@example.com\nSubject: Friday\n\nSee you at 10.", lambda y: None,
              sentence="It's the reply you dictated about Friday.")
    snap("cards", "cards_ask.png")
    panel.hide()
    panel.set_tasks([{"name": "Research flights", "status": "running", "seconds": 134, "cost": 0.4,
                      "detail": "Comparing SAS and Norwegian"}])
    panel.info("Sleep", REPORT)
    snap("cards", "cards_info.png")
    live.stop_typing()
    time.sleep(0.3)
    ui_bridge.send({"t": "quit"})
    time.sleep(1)


if __name__ == "__main__":
    main()
