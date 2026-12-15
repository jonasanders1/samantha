"""The linear echo canceller removes what the Mac plays and leaves your voice alone; ducking; voice chunks."""
import numpy as np

from samantha.capture import CHUNK, SAMPLE_RATE, EchoCancelledMic, LinearEchoCanceller
from samantha.duck import Ducker
from samantha.tts import shape


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x))) + 1e-12)


def test_removes_echo_keeps_voice():
    rng = np.random.default_rng(1)
    n = 12 * SAMPLE_RATE
    ref = rng.standard_normal(n).astype(np.float32) * 0.1           # what the Mac plays
    room = np.zeros(800, np.float32)
    room[40], room[300] = 0.6, 0.2                                    # speaker -> mic: delay + a reflection
    echo = np.convolve(ref, room)[:n].astype(np.float32)
    voice = np.zeros(n, np.float32)
    t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
    voice[10 * SAMPLE_RATE:11 * SAMPLE_RATE] = 0.05 * np.sin(2 * np.pi * 220 * t)
    c = LinearEchoCanceller()
    out = np.concatenate([c.process(echo[i:i + CHUNK] + voice[i:i + CHUNK], ref[i:i + CHUNK])
                          for i in range(0, n, CHUNK)])
    late = slice(8 * SAMPLE_RATE, 10 * SAMPLE_RATE)
    assert 20 * np.log10(_rms(echo[late]) / _rms(out[late])) > 20     # echo down by more than 20 dB
    talk = slice(10 * SAMPLE_RATE + 800, 11 * SAMPLE_RATE - 800)
    assert abs(20 * np.log10(_rms(out[talk]) / _rms(voice[talk]))) < 2  # your voice within 2 dB


def test_several_listeners_share_the_mic():
    mic = EchoCancelledMic.__new__(EchoCancelledMic)
    mic.blocksize, mic._sinks = 512, {}
    import threading

    mic._lock = threading.Lock()
    got = {"a": 0, "b": 0}
    a = mic.stream(lambda d, n, t, s: got.__setitem__("a", got["a"] + n))
    b = mic.stream(lambda d, n, t, s: got.__setitem__("b", got["b"] + n), blocksize=1280)
    with a:
        b.start()
        assert len(mic._sinks) == 2
        b.stop()
    assert mic._sinks == {}


def test_ducking_restores_exactly_and_respects_the_user():
    vol = {"v": 60}
    d = Ducker(0.3, playing=lambda: True, get=lambda: vol["v"], set_=lambda v: vol.__setitem__("v", v))
    d.listening(True)
    assert vol["v"] == 18
    d.listening(False)
    assert vol["v"] == 60
    d.listening(True)
    vol["v"] = 40          # the user turned it up while talking: leave it
    d.listening(False)
    assert vol["v"] == 40
    quiet = Ducker(0.3, playing=lambda: False, get=lambda: 50, set_=lambda v: (_ for _ in ()).throw(AssertionError))
    quiet.listening(True)  # nothing playing: volume untouched
    quiet.listening(False)


def test_voice_chunks_lose_model_silence_and_get_a_short_pause():
    sr = 24000
    x = np.concatenate([np.zeros(int(0.4 * sr)), 0.3 * np.ones(sr), np.zeros(int(0.5 * sr))]).astype(np.float32)
    y = shape(x, sr, "Hello there.")
    assert abs(len(y) / sr - (1.0 + 0.03 + 0.06 + 0.22)) < 0.02
    assert abs(len(shape(x, sr, "so,")) / sr - (1.0 + 0.03 + 0.06 + 0.12)) < 0.02
