"""Mic sensitivity: how loud and how close a voice must be before Samantha treats it as you talking.

Echo cancelling removes what the Mac plays. Sound from elsewhere in the room (a TV, people talking) isn't in the
Mac's output, so it can't be subtracted; but your voice at the Mac is loud and direct, and a TV across the room is
quieter. This gate asks for speech that is loud enough in absolute terms *and* clearly above the room's background
(tracked all the time). The higher steps also ask the "Hey Samantha" detector and the speech detector to be surer.

Steps 1-5 (menu slider, config stt.sensitivity), plus "auto": learns how loud your voice is from turns you start
with the shortcut and sets the bar a little below that.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

STEPS = {
    # step: label, speech-detector threshold, "Hey Samantha" threshold, min level dBFS, dB above the background
    1: ("Very sensitive", 0.40, 0.40, -90.0, 0.0),
    2: ("Normal", 0.50, 0.50, -90.0, 0.0),          # how she always worked: no level gate
    3: ("Less sensitive", 0.50, 0.55, -46.0, 8.0),
    4: ("Low", 0.55, 0.60, -41.0, 10.0),
    5: ("Close voice only", 0.60, 0.70, -37.0, 12.0),
}
DEFAULT = 2


def db(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=np.float32)
    return float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9)) if len(x) else -180.0


@dataclass
class Profile:
    label: str
    vad: float
    wake: float
    min_db: float
    margin_db: float


class Sensitivity:
    def __init__(self, step: int | str = DEFAULT, vad_default: float = 0.5, wake_default: float = 0.5):
        self.auto = False
        self.step = DEFAULT
        self.vad_default, self.wake_default = vad_default, wake_default
        self.floor = -60.0             # background level, dBFS (tracked)
        self.level = -120.0            # latest level, for the meter
        self.peak = -120.0             # recent loudest speech level (decays), for the meter
        self.voice_ref: float | None = None  # auto: your typical speech level from shortcut turns
        self._voice_n = 0
        self._t = None
        self._hist: deque = deque()  # (time, level) over the last few seconds, for the background estimate
        self._lock = threading.Lock()
        self.set(step)

    # -- settings -------------------------------------------------------------
    def set(self, step: int | str) -> None:
        if str(step).lower() == "auto":
            self.auto = True
        else:
            self.auto = False
            self.step = min(5, max(1, int(step)))

    @property
    def setting(self) -> int | str:
        return "auto" if self.auto else self.step

    def profile(self) -> Profile:
        if self.auto:
            ref = self.voice_ref
            if ref is None or self._voice_n < 3:  # not learned yet: like "Less sensitive"
                label, vad, wake, mn, mg = STEPS[3]
                return Profile("Auto (learning)", vad, wake, mn, mg)
            return Profile("Auto", 0.5, 0.55, max(-60.0, ref - 10.0), 8.0)
        label, vad, wake, mn, mg = STEPS[self.step]
        if self.step == DEFAULT:  # "Normal" keeps the thresholds in config.yaml
            vad, wake = self.vad_default, self.wake_default
        return Profile(label, vad, wake, mn, mg)

    @property
    def vad(self) -> float:
        return self.profile().vad

    @property
    def wake(self) -> float:
        return self.profile().wake

    def bar(self) -> float:
        """The level speech has to reach right now (dBFS)."""
        p = self.profile()
        return max(p.min_db, self.floor + p.margin_db) if p.margin_db or p.min_db > -90 else -90.0

    # -- audio ----------------------------------------------------------------
    def loud_enough(self, level_db: float) -> bool:
        return level_db >= self.bar()

    def observe(self, frame: np.ndarray, now: float | None = None) -> float:
        """Track the background and the meter. Returns the frame's level."""
        lv = db(frame)
        now = time.monotonic() if now is None else now
        with self._lock:
            dt = 0.03 if self._t is None else min(1.0, max(0.0, now - self._t))
            self._t = now
            self.level = lv
            # background = the quieter moments of the last 6 s (15th percentile): a room's hum, a TV's level
            # between words. Your own short commands don't lift it much; a TV that keeps talking does.
            h = self._hist
            if not h or now - h[-1][0] >= 0.05 or now < h[-1][0]:
                if h and now < h[-1][0]:
                    h.clear()
                h.append((now, lv))
                while h and now - h[0][0] > 6.0:
                    h.popleft()
                if len(h) >= 10:
                    self.floor = float(np.percentile([v for _, v in h], 15))
                else:
                    self.floor = min(self.floor, lv) if len(h) > 1 else lv
            self.peak = max(lv, self.peak - 6.0 * dt)
        return lv

    def gate(self, frame: np.ndarray, prob: float) -> float:
        """A speech-detector probability, set to 0 when the sound is too quiet or not above the background."""
        lv = self.observe(frame)
        return prob if self.loud_enough(lv) else 0.0

    def learn_voice(self, frames: list[np.ndarray], probs: list[float] | None = None) -> None:
        """Auto: a turn you started with the shortcut, so it's your voice. Learn its typical speech level."""
        lv = [db(f) for f in frames if len(f)]
        if probs is not None:
            lv = [v for v, p in zip(lv, probs) if p >= 0.5]
        if len(lv) < 8:
            return
        ref = float(np.percentile(lv, 70))
        with self._lock:
            self.voice_ref = ref if self.voice_ref is None else 0.7 * self.voice_ref + 0.3 * ref
            self._voice_n += 1


SENS = Sensitivity()
METER_SOURCE = None  # set by the assistant: callback -> a stream on the echo-cancelled mic (for the menu's meter)


def configure(stt_cfg: dict, trigger_cfg: dict | None = None) -> Sensitivity:
    SENS.vad_default = float(stt_cfg.get("vad_threshold", 0.5))
    SENS.wake_default = float((trigger_cfg or {}).get("voice_wake_threshold", 0.5))
    SENS.set(stt_cfg.get("sensitivity", DEFAULT))
    return SENS


def save(setting: int | str, path) -> None:
    """Write stt.sensitivity to config.yaml (keeps the rest of the file as it is)."""
    import re
    from pathlib import Path

    p = Path(path)
    text = p.read_text()
    value = "auto" if str(setting) == "auto" else str(int(setting))
    if re.search(r"(?m)^  sensitivity: ", text):
        text = re.sub(r"(?m)^  sensitivity: \S+", f"  sensitivity: {value}", text, count=1)
    else:
        text = re.sub(r"(?m)^stt:\n", f"stt:\n  sensitivity: {value}                  # mic sensitivity 1-5 or auto "
                      "(menu slider; 2 = normal, 5 = close voice only)\n", text, count=1)
    p.write_text(text)
