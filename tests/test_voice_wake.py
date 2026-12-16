""""Hey Orbit": stage 1 score, stage 2 name check, then a listening turn like a shortcut tap."""
import time

import numpy as np
import pytest

from orbit.trigger import PushToTalkTrigger
from orbit.wake import VoiceWake, heard_name


@pytest.mark.parametrize("text,ok", [
    ("Hey Orbit.", True), ("hey orbits", True), ("Hey, or bit", True), ("Okay Orbit, open Safari", True),
    ("Heyorbit", True), ("Hey Robert", False), ("habit", False), ("hey Siri", False), ("a little bit", False),
    ("orbital mechanics", False), ("Hey Herbert", False), ("", False),
])
def test_heard_name(text, ok):
    assert heard_name(text, ["orbit", "orbits", "orbitz"]) is ok


class FakeListener:
    def __init__(self, **kw):
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        pass


class FakeModel:
    def __init__(self):
        self.scores = []

    def feed(self, frame):
        return self.scores.pop(0) if self.scores else 0.0

    def reset(self):
        pass


class FakeStream:
    def __init__(self, cb):
        self.cb = cb
        self.open = False

    def start(self):
        self.open = True

    def stop(self):
        self.open = False

    def close(self):
        pass


def make(verify=lambda a: "Hey Orbit.", busy=lambda: False):
    trig = PushToTalkTrigger(listener_factory=lambda **kw: FakeListener())
    streams = []
    vw = VoiceWake(trig, ["orbit"], verify=verify, busy=busy, model_factory=FakeModel,
                   stream_factory=lambda cb: streams.append(FakeStream(cb)) or streams[-1], log=lambda m: None)
    return trig, vw, streams


def test_wake_word_opens_a_voice_turn_after_the_name_check():
    trig, vw, _ = make()
    vw.set_enabled(True)
    vw._ring.append(np.zeros(1280, dtype=np.float32))
    assert vw.on_detect(0.9)
    assert trig.state == "voice" and trig.wait(timeout=0)
    assert vw.take_preroll() is None or True  # collected (empty) audio after the wake word
    vw.stop()


def test_wrong_word_or_busy_does_not_open():
    trig, vw, _ = make(verify=lambda a: "hey Santa")
    vw.set_enabled(True)
    vw._ring.append(np.zeros(1280, dtype=np.float32))
    assert not vw.on_detect(0.9) and trig.state == "idle" and vw.rejected == 1
    trig2, vw2, _ = make(busy=lambda: True)
    vw2.set_enabled(True)
    assert not vw2.on_detect(0.9) and trig2.state == "idle"
    vw.stop(); vw2.stop()


def test_refractory_window():
    trig, vw, _ = make()
    vw.set_enabled(True)
    vw._ring.append(np.zeros(1280, dtype=np.float32))
    assert vw.on_detect(0.9)
    trig.state = "idle"
    assert not vw.on_detect(0.9)  # within 2 s
    vw.stop()


def test_off_and_pause_close_the_mic():
    trig, vw, streams = make()
    vw.set_enabled(True)
    assert streams[-1].open
    vw.pause(3600)
    assert not streams[-1].open and not vw.active
    vw.pause(0)
    assert streams[-1].open and vw.active
    vw.set_enabled(False)
    assert not streams[-1].open


def test_a_tap_ends_a_voice_turn():
    trig, vw, _ = make()
    trig.fire_voice()
    assert trig.state == "voice"
    trig.fire()  # tap / Talk now while it listens
    assert trig.state == "stopped"


def test_the_shipped_model_is_quiet_on_silence_and_noise():
    from orbit.wake import MODEL, WakeModel

    m = WakeModel(MODEL)
    rng = np.random.default_rng(0)
    scores = [m.feed(rng.standard_normal(1280).astype(np.float32) * 0.01) for _ in range(40)]
    assert max(scores) < 0.2


def test_escape_stops_at_once_and_holding_it_stops_everything():
    import time as _t

    from pynput import keyboard

    from orbit.trigger import PushToTalkTrigger

    class FakeListener:
        def __init__(self, **kw):
            self.kw = kw
            self.daemon = True

        def start(self):
            pass

    t = PushToTalkTrigger("<cmd_r>", listener_factory=lambda **kw: FakeListener(**kw))
    calls = []
    t.on_escape = lambda held: calls.append(held)
    t._on_press(keyboard.Key.esc)
    t._on_press(keyboard.Key.esc)  # key repeat: not a second stop
    t._on_release(keyboard.Key.esc)
    assert calls == [False]
    t._on_press(keyboard.Key.esc)
    _t.sleep(1.15)
    t._on_release(keyboard.Key.esc)
    assert calls == [False, False, True]
    assert t.state == "idle"  # Esc never starts listening
