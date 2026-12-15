"""Hands-free flow: "Hey Samantha" waits for you, noise is dropped, and she listens on after replying."""
import threading
import time
import types

import numpy as np

from samantha.conversation import Conversation
from samantha.intent import real_request
from samantha.stt import Endpointer


def test_a_breath_or_the_tail_of_her_name_does_not_start_a_turn():
    ep = Endpointer(0.5, silence_ms=1000, no_speech_timeout_s=5, min_speech_ms=250)
    f = np.zeros(512, np.float32)
    for p in [0.9, 0.9, 0.9] + [0.0] * 40:       # ~0.1 s of "...tha", then you think for 1.3 s
        assert ep.push(f, p) == "waiting"
    states = [ep.push(f, 0.9) for _ in range(12)]  # now you speak
    assert ep.started and states[-1] == "speech"
    ends = [ep.push(f, 0.0) for _ in range(40)]
    assert "done" in ends and ends.index("done") >= 30  # ~1 s pause before it ends, not 0.7 s


def test_nothing_said_after_the_name_ends_quietly():
    ep = Endpointer(0.5, no_speech_timeout_s=5, min_speech_ms=250)
    f = np.zeros(512, np.float32)
    st = [ep.push(f, 0.0) for _ in range(200)]
    assert "timeout" in st and not ep.started


def test_noise_is_dropped_short_answers_pass():
    for t in ["Okay.", "Yeah.", "Uh", "Hmm.", "Thanks.", "", "Is a matter?"]:
        assert not real_request(t)[0], t
    for t in ["Pause.", "Stop.", "Next song.", "Turn off battery saving.", "What's the weather tomorrow?"]:
        assert real_request(t)[0], t
    for t in ["Yes.", "No.", "The second one.", "Eirik."]:
        assert real_request(t, after_question=True)[0], t
    assert not real_request("Uh", after_question=True)[0]
    assert not real_request("Pause the music", loud_fraction=0.1)[0]  # mostly under the sensitivity line: a TV
    assert real_request("Okay.", hands_free=False)[0]                 # you pressed the shortcut


def test_three_turn_conversation_without_the_wake_word(monkeypatch):
    """Shortcut once; after each reply she listens on by herself. A stray "uh" is skipped, silence ends it."""
    import samantha.assistant as A

    handled, recordings = [], []
    heard = iter(["What's on my calendar today?", "Uh", "Move the second one to tomorrow.", "Yes.", None])
    presses = iter([True] + [False] * 400)

    class Trig:
        pressed = threading.Event()
        state = "tap"

        def wait(self, timeout=None):
            try:
                p = next(presses)
            except StopIteration:
                raise KeyboardInterrupt
            if not p:
                time.sleep(0.002)
            return p

    class Lst:
        def record_ptt(self, trig, max_s=60):
            return np.ones(16000, np.float32), {"vad_end": time.perf_counter()}

        def record(self, conversational=False, **kw):
            recordings.append(conversational)
            nxt = next(heard)
            if nxt is None:
                return np.zeros(0, np.float32), {"vad_end": time.perf_counter()}
            self.nxt = nxt
            return np.ones(16000, np.float32), {"vad_end": time.perf_counter()}

        def transcribe(self, audio):
            if not hasattr(self, "nxt"):
                return next(heard)
            return self.nxt

    class Spk:
        speaking = False
        first_audio_at = None
        history = []

        def speak(self, t):
            pass

        def stop(self):
            pass

        def wait(self):
            pass

        def reset_timer(self):
            pass

    replies = iter(["You have two meetings. Want me to move one?", "Moved it. Anything else?", "Done."])

    class J:
        busy = False

        def handle(self, text, heard_at=None, on_done=None):
            handled.append(text)
            on_done(types.SimpleNamespace(sentences=[next(replies)]))
            return "guard"

        def stop(self):
            pass

    monkeypatch.setattr(A, "tick", lambda cfg, key="ack_sound": None)
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    conv = Conversation(speak=lambda t: None)
    A._push_loop({"trigger": {"follow_up": "always"}}, J(), conv, Lst(), Spk(), Trig(), lambda s: None,
                 lambda: "", 8)
    assert handled == ["What's on my calendar today?", "Move the second one to tomorrow.", "Yes."]
    assert all(recordings)  # every turn after the first was hands-free
