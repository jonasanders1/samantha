"""Deciding whether an utterance is for Samantha: transcript name, fuzzy name, wake-word score."""

import numpy as np
import pytest

from samantha.stt import WakeDetector
from samantha.trigger import address, name_likeness

NAMES = ["samantha", "jarvis", "jervis", "jarvi", "javis"]


@pytest.mark.parametrize("text,wake,command,reason", [
    ("Samantha, open Safari.", 0.0, "open Safari.", "name"),
    ("Hey Jervis, pause the music.", 0.0, "pause the music.", "name"),
    ("Jarvas, open safari.", 0.0, "Open safari", "name"),           # near-exact mishearing
    ("H. RBS, can you play um", 0.9, "Can you play um", "wake"),      # name dropped, wake model heard it
    ("Play My Liked Songs playlist on Spotify", 0.8, "Play My Liked Songs playlist on Spotify", "wake"),
    ("Davis, play my light songs", 0.28, "Play my light songs", "wake"),
    ("Java is open safari.", 0.47, "Open safari", "wake"),
    ("Davis, play jazz", 0.12, "Play jazz", "fuzzy"),
    ("Charbis", 0.0, "", "name"),
])
def test_addressed(text, wake, command, reason):
    assert address(text, NAMES, wake) == (command, reason)


@pytest.mark.parametrize("text,wake", [
    ("Play My Liked Songs playlist on Spotify", 0.05),
    ("Travis is coming over later.", 0.15),
    ("The service was really slow today.", 0.001),
    ("Davis, play jazz", 0.02),
    ("Harvest season starts in September.", 0.017),
    ("Can you play a song for me?", 0.0),
    ("Marvin is here", 0.0),
])
def test_not_addressed(text, wake):
    assert address(text, NAMES, wake)[0] is None


def test_name_likeness():
    assert name_likeness("Java is open")[1] == 2
    assert name_likeness("Play my songs")[0] < 0.45


class FakeModel:
    def __init__(self, scores):
        self.scores = list(scores)

    def predict(self, chunk):
        assert chunk.dtype == np.int16 and len(chunk) == 1280
        return {"hey_jarvis": self.scores.pop(0) if self.scores else 0.0}


def test_wake_detector_windows():
    w = WakeDetector.__new__(WakeDetector)
    w.model, w._buf, w.history = FakeModel([0.0, 0.9, 0.0]), np.zeros(0, dtype=np.int16), []
    frame = np.zeros(512, dtype=np.float32)
    for i in range(8):  # 8 x 512 = 4096 samples = 3 chunks of 1280
        w.feed(frame, now=float(i))
    assert [round(t) for t, _ in w.history] == [2, 4, 7]
    assert w.max_between(3, 5) == 0.9 and w.max_between(5, 8) == 0.0
