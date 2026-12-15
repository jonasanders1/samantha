"""Echo-cancelled capture: resampling, WebRTC AEC, and the helper protocol (with a fake helper, no audio devices)."""

import os
import stat
import sys
import textwrap
import time

import numpy as np
import pytest

pytest.importorskip("livekit")
pytest.importorskip("scipy")

from samantha.capture import CHUNK, Decimator, EchoCancelledMic, EchoCanceller, _db  # noqa: E402


def test_decimator_blockwise_matches_and_filters():
    rate = 48000
    t = np.arange(rate) / rate
    x = (np.sin(2 * np.pi * 1000 * t) + np.sin(2 * np.pi * 12000 * t)).astype(np.float32)
    one = Decimator(rate)(x)
    d = Decimator(rate)
    parts = np.concatenate([d(x[i:i + 337]) for i in range(0, len(x), 337)])
    assert len(one) == len(parts) == 16000
    assert np.allclose(one, parts, atol=1e-5)
    spec = np.abs(np.fft.rfft(one[2000:]))
    freqs = np.fft.rfftfreq(len(one) - 2000, 1 / 16000)
    assert spec[np.argmin(abs(freqs - 1000))] > 100 * spec[np.argmin(abs(freqs - 4000))]  # 12 kHz is gone (no alias at 4 kHz)


def speechy(n, seed):
    """Noise bursts shaped like syllables: enough for the echo canceller to adapt."""
    rng = np.random.default_rng(seed)
    env = np.repeat(rng.random(n // 1600 + 1) > 0.3, 1600)[:n] * 0.3
    return (np.convolve(rng.normal(0, 1, n), np.ones(4) / 4, "same") * env).astype(np.float32)


def test_echo_canceller_removes_the_macs_audio():
    n = 16000 * 12
    ref = speechy(n, 1)
    echo = np.zeros(n, dtype=np.float32)
    echo[480:] = 0.5 * ref[:-480]  # 30 ms later, quieter
    aec = EchoCanceller()
    out = np.concatenate([aec.process(echo[k:k + CHUNK], ref[k:k + CHUNK]) for k in range(0, n - CHUNK + 1, CHUNK)])
    tail = slice(16000 * 6, None)
    assert _db(echo[tail]) - _db(out[tail]) > 20


FAKE = textwrap.dedent("""\
    import sys, numpy as np
    rate = 48000
    sys.stdout.buffer.write(b"SAMANTHA-CAPTURE 48000\\n"); sys.stdout.flush()
    rng = np.random.default_rng(0)
    for i in range(300):  # 3 s of 10 ms blocks: mic hears a quiet tone, the Mac plays nothing
        t = (np.arange(480) + i * 480) / rate
        mic = 0.1 * np.sin(2 * np.pi * 440 * t)
        block = np.stack([mic, np.zeros(480)], axis=1).astype(np.float32)
        sys.stdout.buffer.write(block.tobytes()); sys.stdout.flush()
""")


def test_helper_protocol(tmp_path):
    helper = tmp_path / "samantha-capture"
    helper.write_text(f"#!{sys.executable}\n" + FAKE)
    helper.chmod(helper.stat().st_mode | stat.S_IEXEC)
    mic = EchoCancelledMic(blocksize=512, helper=str(helper))
    got = []
    with mic.stream(lambda block, n, t, s: got.append(block.copy())):
        mic.start()
        deadline = time.time() + 10
        while len(got) < 60 and time.time() < deadline:
            time.sleep(0.05)
    mic.stop()
    assert len(got) >= 60 and got[0].shape == (512, 1)
    audio = np.concatenate(got)[:, 0]
    assert _db(audio[16000:]) > -40  # the user's "voice" (the tone) survives


def test_helper_failure_is_reported(tmp_path):
    helper = tmp_path / "samantha-capture"
    helper.write_text("#!/bin/sh\necho 'samantha-capture: no input device' >&2\nexit 1\n")
    os.chmod(helper, 0o755)
    with pytest.raises(RuntimeError, match="no input device|didn't start|failed"):
        EchoCancelledMic(helper=str(helper)).start(timeout=3)
