"""Mic sensitivity: a voice close to the Mac passes, a quieter one across the room doesn't at the higher steps."""
import numpy as np

from samantha import sensitivity
from samantha.sensitivity import Sensitivity


def tone(db, n=512):
    t = np.arange(n) / 16000
    return (np.sin(2 * np.pi * 220 * t) * np.sqrt(2) * 10 ** (db / 20)).astype(np.float32)


def run(s, db, secs, t0=0.0):
    for i in range(int(secs / 0.032)):
        s.observe(tone(db), now=t0 + i * 0.032)
    return t0 + secs


def test_normal_step_has_no_level_limit():
    s = Sensitivity(2)
    run(s, -58, 3)
    assert s.gate(tone(-70), 0.9) == 0.9


def test_close_voice_only_blocks_a_tv_but_not_you():
    s = Sensitivity(5)
    t = run(s, -58, 3)            # quiet room
    t = run(s, -46, 6, t)         # TV across the room keeps talking: it becomes the background
    assert not s.loud_enough(-46)
    assert s.loud_enough(-28)     # you, at the Mac
    assert s.floor > -50


def test_steps_get_stricter():
    bars = []
    for step in range(1, 6):
        s = Sensitivity(step)
        run(s, -58, 3)
        bars.append(s.bar())
    assert bars == sorted(bars) and bars[-1] > -40
    assert Sensitivity(5).wake > Sensitivity(2).wake


def test_auto_learns_your_voice():
    s = Sensitivity("auto")
    assert s.profile().label == "Auto (learning)"
    for _ in range(3):
        s.learn_voice([tone(-28)] * 20, [0.9] * 20)
    assert s.profile().label == "Auto" and abs(s.bar() - max(-38.0, s.floor + 8)) < 3


def test_saved_in_config(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("stt:\n  model: x\n")
    sensitivity.save(4, p)
    assert "  sensitivity: 4" in p.read_text()
    sensitivity.save("auto", p)
    assert "  sensitivity: auto" in p.read_text() and p.read_text().count("sensitivity:") == 1
