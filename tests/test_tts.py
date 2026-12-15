import wave

import numpy as np

from samantha.tts import write_wav


def test_write_wav_fades_and_limits(tmp_path):
    x = np.full(24000, 1.5, dtype=np.float32)  # too loud, and starts/ends on a jump
    p = tmp_path / "a.wav"
    write_wav(str(p), x, 24000)
    with wave.open(str(p)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (24000, 1, 2)
        y = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2") / 32767
    assert abs(y[0]) < 0.01 and abs(y[-1]) < 0.01
    assert y.max() <= 0.9


def test_split_clauses_keeps_pieces_long_enough():
    from samantha.tts import split_clauses

    assert split_clauses("Hi Alex, Globex fix is done: all 42 tests pass and the branch is pushed.") == [
        "Hi Alex, Globex fix is done:", "all 42 tests pass and the branch is pushed."]
    assert split_clauses("Yes, done.") == ["Yes, done."]
