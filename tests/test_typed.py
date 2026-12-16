"""Typing to Orbit: the inbox, learning names a spoken request got wrong, and the type-box shortcut."""
from orbit import typed


def setup_function(_):
    while typed.take() is not None:
        pass
    typed._last_heard[:] = ["", 0.0]


def test_submit_and_take():
    assert not typed.submit("   ")
    assert typed.submit(" Ring meg 41 22 33 44 ")
    assert typed.has()
    assert typed.take() == "Ring meg 41 22 33 44"
    assert typed.was_typed("Ring meg 41 22 33 44")
    assert not typed.was_typed("something else")
    assert typed.take() is None


def test_a_typed_name_fixes_what_was_heard():
    assert typed.fixes("send pear the invoice", "Per") == [("Per", "pear")]
    assert typed.fixes("send it to Pearl on Slack", "send it to Perl on Slack") == [("Perl", "Pearl")]
    assert typed.fixes("ring bjorn", "Bjørn") == [("Bjørn", "bjorn")]


def test_plain_words_numbers_and_known_names_are_not_learned():
    assert typed.fixes("call me at four", "41223344") == []
    assert typed.fixes("open the invoice", "open the receipt") == []
    assert typed.fixes("email Acme about Friday", "Acme") == []
    assert typed.fixes("play some music", "Globex") == []  # nothing it could have been heard as


def test_learn_from_adds_to_the_vocabulary_once():
    added = []
    typed.heard("send pear the invoice")
    assert typed.learn_from("Per", add=lambda w, h: added.append((w, h))) == ["Per (heard as pear)"]
    assert added == [("Per", "pear")]
    assert typed.learn_from("Per", add=lambda w, h: added.append((w, h))) == []  # used up
    assert len(added) == 1


def test_no_learning_long_after_the_spoken_request():
    typed.heard("send pear the invoice")
    typed._last_heard[1] -= typed.FIX_WINDOW_S + 1
    assert typed.learn_from("Per", add=lambda w, h: None) == []


def test_type_shortcut_opens_the_box_and_isnt_a_recording():
    from pynput.keyboard import Key, KeyCode

    from tests.test_v2 import ptt

    t, lst = ptt()
    opened = []
    t.on_type = lambda: opened.append(1)
    lst.on_press(Key.cmd_r)          # Right Command down: a recording starts...
    lst.on_press(Key.shift)
    lst.on_press(Key.space)          # ...but it was Cmd+Shift+Space
    assert opened == [1]
    assert t.state == "cancel"
    for k in (Key.space, Key.shift, Key.cmd_r):
        lst.on_release(k)
    lst.on_press(KeyCode.from_char("a"))
    assert opened == [1]


def _loop(presses, handled, ask=None, answers=None, learned=None, monkeypatch=None, live=None, reply=None):
    """Run assistant._push_loop with fakes; typed text is put in the inbox by the fake trigger."""
    import threading
    import time

    import numpy as np

    import orbit.assistant as A
    from orbit.conversation import Conversation

    steps = iter(presses)

    class Trig:
        pressed = threading.Event()
        state = "idle"
        toggle = True

        def wait(self, timeout=None):
            step = next(steps)
            if step is KeyboardInterrupt:
                raise KeyboardInterrupt
            if isinstance(step, str):
                typed.submit(step)
                return False
            if callable(step):  # something happens while it waits (a key, a look at the screen)
                step(self)
                return False
            return step

    class Lst:
        def record_ptt(self, trig, max_s=60):
            return np.ones(16000, dtype=np.float32), {"vad_end": time.perf_counter()}

        def record(self, **kw):
            return np.zeros(0, dtype=np.float32), {"aborted": 1.0}

        def transcribe(self, audio):
            return "send pear the invoice"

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

    class J:
        busy = False

        def handle(self, text, heard_at=None, on_done=None):
            handled.append(text)
            if reply and live is not None:
                live.sentence(reply)
            if ask:
                threading.Thread(target=lambda: answers.append(conv.ask(ask, timeout=5)), daemon=True).start()
                time.sleep(0.2)
            return "instant"

        def stop(self):
            pass

    monkeypatch.setattr(A, "tick", lambda *a: None)
    monkeypatch.setattr("orbit.vocabulary.add", lambda w, h="": learned.append((w, h)) if learned is not None else None)
    conv = Conversation(speak=lambda t: None)
    A._push_loop({"trigger": {"voice_answer_s": 0}}, J(), conv, Lst(), Spk(), Trig(), lambda s: None,
                 lambda: "", 0, live=live)


def test_typed_text_is_a_request_and_teaches_a_misheard_name(monkeypatch):
    handled, learned = [], []
    _loop([True, "Per", False, KeyboardInterrupt], handled, learned=learned, monkeypatch=monkeypatch)
    assert handled == ["send pear the invoice", "Per"]
    assert learned == [("Per", "pear")]


def test_typed_yes_answers_her_question(monkeypatch):
    handled, answers = [], []
    _loop(["Send the invoice to Acme", "yes", False, False, False, False, KeyboardInterrupt], handled, ask="Should I send it?",
          answers=answers, monkeypatch=monkeypatch)
    import time
    time.sleep(0.3)
    assert handled == ["Send the invoice to Acme"]
    assert answers == [True]


def test_a_typed_answer_stays_on_screen_until_esc(monkeypatch):
    """The answer to a typed request stays in the live window (not the request alone, not gone) until you
    act on it: Esc on the idle loop puts it away."""
    import time

    from orbit.live import LiveFeed

    live, seen, handled = LiveFeed(), [], []

    def look(_trig):
        time.sleep(0.2)  # the turn's done() runs on its own thread
        seen.append((live.state.mode, live.state.you, list(live.state.reply), bool(live.state.finished)))

    _loop(["What time is it in Tokyo?", look, look, lambda t: t.on_escape(False), look, KeyboardInterrupt],
          handled, monkeypatch=monkeypatch, live=live, reply="It's 3 in the morning in Tokyo.")
    answer = ("responding", "What time is it in Tokyo?", ["It's 3 in the morning in Tokyo."], True)
    assert seen[:2] == [answer, answer]
    assert seen[2][0] == "hidden"
