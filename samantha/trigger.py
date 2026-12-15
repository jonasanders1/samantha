"""What starts a command: always listening for "Samantha, ...", a global hotkey, the wake word "hey Jarvis", or Enter."""

from __future__ import annotations

import queue
import re
import threading
import time

import numpy as np


CHIME = "/System/Library/Sounds/Tink.aiff"
HOTKEY_NAMES = {"<alt_r>": "right Option", "<alt>": "Option", "<cmd_r>": "right Command"}


class AlwaysTrigger:
    """Hands-free: the mic is always on and a command must contain the name ("Samantha, open Safari").

    A global shortcut (default: tap right Option) can be used at the same time:
    it plays a chime and the next thing you say is taken as a command, no name
    needed. While paused, the mic is closed and only the shortcut opens it.
    The name check happens after transcription (see strip_name).
    """

    def __init__(self, hotkey: str | None = "<alt_r>", chime: bool = True):
        self._event = threading.Event()
        self._pressed_at = 0.0
        self.paused = False
        self.chime = chime
        self.hotkey = hotkey
        self.on_press = None  # callback, e.g. stop speaking and show "listening"
        self.hotkey_ok = False
        if hotkey:
            try:
                from pynput import keyboard

                self._listener = keyboard.GlobalHotKeys({hotkey: self.fire})
                self._listener.daemon = True
                self._listener.start()
                self.hotkey_ok = True
            except Exception as e:  # no display / no permission
                print(f"[trigger] Shortcut unavailable ({e}). Say the name instead.")

    def fire(self) -> None:
        """Shortcut pressed (or "Talk now" in the menu): take the next utterance as a command."""
        self._pressed_at = time.perf_counter()
        self._event.set()
        if self.chime:
            import subprocess

            subprocess.Popen(["afplay", CHIME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if self.on_press:
            self.on_press()

    def wait(self) -> None:
        while self.paused and not self._event.wait(0.5):  # mic closed until the shortcut (or un-pause)
            pass

    def take_press(self, speech_end: float | None) -> bool:
        """True if the shortcut was pressed before this utterance ended (then it is a command).

        A press after the utterance stays pending for the next one; a press
        with nothing said for 8 seconds expires.
        """
        if not self._event.is_set():
            return False
        if speech_end is not None and self._pressed_at <= speech_end:
            self._event.clear()
            return True
        if time.perf_counter() - self._pressed_at > 8:
            self._event.clear()
        return False

    @property
    def pending(self) -> bool:
        return self._event.is_set()

    def describe(self) -> str:
        key = HOTKEY_NAMES.get(self.hotkey or "", self.hotkey)
        tap = f' or tap {key} and speak' if self.hotkey_ok else ""
        return f'Say "Samantha, open Safari"{tap}.'


# Said on its own, "Jarvis" (the name the wake model knows) is often heard as "Charbis", "Chargus" or "Charges"
# (a soft J, no sentence around it). Only a whole utterance of one or two words
# like that counts as the name, so a real sentence never triggers it.
_LONE_NAME = re.compile(r"^(?:(?:hey|hi|ok|okay|page)[\s,]+)?\w?(?:j|ch|sh|dj|g)?ar(?:v|b|g)[aeiou]+[sz]?[.!?,]*$", re.I)


def strip_name(text: str, names: list[str]) -> str | None:
    """Return the command with the name removed, "" if only the name was said, None if no name.

    "Samantha, open Safari." -> "open Safari."; "Open Safari, Samantha." -> "Open Safari."
    """
    if not names:
        return text.strip()
    if _LONE_NAME.match(text.strip()):
        return ""
    pattern = re.compile(
        r"(?:\b(?:hey|hi|ok|okay)[\s,]+)?\b(?:" + "|".join(re.escape(n) for n in names) + r")\b[\s,.!?:;-]*", re.I
    )
    if not pattern.search(text):
        return None
    rest = pattern.sub(" ", text, count=1)
    rest = re.sub(r"\s+", " ", rest).strip(" ,;:-")
    return "" if not re.search(r"\w", rest) else rest


_GREETING = {"hey", "hej", "hi", "ok", "okay", "h", "a", "eh", "yo"}


def _letters(word: str) -> str:
    return re.sub(r"[^a-z]", "", word.lower())


def name_likeness(text: str) -> tuple[float, int]:
    """How much the start of `text` sounds like "(hey) Jarvis" (the wake model's name): (best ratio, number of words it covers).

    "Davis, play ..." -> (0.73, 1); "Java is open Safari" -> (0.83, 2); "Play my ..." -> (0.2, 1).
    """
    import difflib

    words = text.split()
    best = (0.0, 0)
    for n in (1, 2, 3):
        if len(words) < n:
            break
        chunk = words[:n]
        if chunk[0].lower().strip(".,!?") in _GREETING and n > 1:
            chunk = chunk[1:]
        joined = "".join(_letters(w) for w in chunk)
        if not joined:
            continue
        r = difflib.SequenceMatcher(None, joined, "jarvis").ratio()
        if r > best[0]:
            best = (r, n)
    return best


def _drop_name_fragment(words: list[str]) -> list[str]:
    """Drop a misheard "(hey) Jarvis" at the start: "H. RBS, play" -> "play"; "Java is open" -> "open"."""
    import difflib

    def r(w: str) -> float:
        return difflib.SequenceMatcher(None, _letters(w), "jarvis").ratio() if _letters(w) else 0.0

    i = 1 if words and words[0].lower().strip(".,!?") in _GREETING else 0
    if i + 1 < len(words) and r(words[i] + words[i + 1]) >= 0.7 and r(words[i]) < 0.7:
        return words[i + 2:]
    if i < len(words) and r(words[i]) >= 0.4:
        return words[i + 1:]
    return words[i:]


def address(text: str, names: list[str], wake: float = 0.0, wake_threshold: float = 0.2,
            weak_threshold: float = 0.1, fuzzy: float = 0.7) -> tuple[str | None, str]:
    """Is this utterance for Samantha? Returns (command or None, reason).

    command is None (not for Samantha), "" (only the name: wait for the command) or the command text.
    - the transcript has the name ("Samantha, ...")                      -> reason "name"
    - the wake-word model heard "hey Jarvis" (score >= wake_threshold)      -> reason "wake"; a misheard name
      at the start ("H. RBS, ...", "Davis, ...") is dropped
    - the start only sounds like the name ("Davis", "Travis") and the wake model is at least a bit
      confident (>= weak_threshold)                                     -> reason "fuzzy"
    """
    command = strip_name(text, names)
    if command is not None:
        return command, "name"
    ratio, n = name_likeness(text)
    first = _letters(text.split()[0]) if text.split() else ""
    near_exact = ratio >= 0.8 and n == 1 and len(first) >= 5  # "Jarvas, open Safari"
    if wake >= wake_threshold or near_exact or (ratio >= fuzzy and wake >= weak_threshold):
        rest = " ".join(_drop_name_fragment(text.split()))
        rest = re.sub(r"\s+", " ", rest).strip(" ,.;:-!?")
        rest = rest[:1].upper() + rest[1:] if rest else ""
        reason = "wake" if wake >= wake_threshold else ("name" if near_exact else "fuzzy")
        return ("" if not re.search(r"\w", rest) else rest), reason
    return None, "none"


class HotkeyTrigger:
    """Tap a global hotkey (default: right Option) to start listening.

    Needs Input Monitoring / Accessibility permission for the app running Samantha.
    """

    def __init__(self, hotkey: str = "<alt_r>"):
        from pynput import keyboard

        self._event = threading.Event()
        self.hotkey = hotkey
        self._listener = keyboard.GlobalHotKeys({hotkey: self._event.set})
        self._listener.daemon = True
        self._listener.start()

    def wait(self) -> None:
        self._event.wait()
        self._event.clear()

    def fire(self) -> None:
        """Start listening as if the hotkey was pressed (menu bar 'Talk now')."""
        self._event.set()

    def describe(self) -> str:
        return f"Tap {HOTKEY_NAMES.get(self.hotkey, self.hotkey)} and speak."


class EnterTrigger:
    """Press Enter in the terminal. Needs no extra permissions."""

    def wait(self) -> None:
        input()

    def describe(self) -> str:
        return "Press Enter and speak."


class WakeWordTrigger:
    """Listen continuously for a wake word with openWakeWord (default "hey Jarvis")."""

    CHUNK = 1280  # 80 ms at 16 kHz, what openWakeWord expects

    def __init__(self, model_name: str = "hey_jarvis", threshold: float = 0.5, device=None):
        import openwakeword
        from openwakeword.model import Model

        try:
            self.model = Model(wakeword_models=[model_name], inference_framework="onnx")
        except Exception:
            openwakeword.utils.download_models([model_name])
            self.model = Model(wakeword_models=[model_name], inference_framework="onnx")
        self.name = model_name
        self.threshold = threshold
        self.device = device

    def wait(self) -> None:
        import sounddevice as sd

        q: queue.Queue = queue.Queue()
        self.model.reset()
        with sd.InputStream(
            samplerate=16000, channels=1, dtype="int16", blocksize=self.CHUNK, device=self.device,
            callback=lambda d, n, t, s: q.put(d[:, 0].copy()),
        ):
            while True:
                scores = self.model.predict(np.asarray(q.get(), dtype=np.int16))
                if max(scores.values(), default=0) >= self.threshold:
                    break
        time.sleep(0.05)

    def describe(self) -> str:
        return f"Say '{self.name.replace('_', ' ')}', then your command."


def make_trigger(cfg: dict, device=None):
    mode = cfg.get("mode", "always")
    if mode == "always":
        return AlwaysTrigger(cfg.get("hotkey") or None, cfg.get("chime", True))
    if mode == "wakeword":
        return WakeWordTrigger(cfg.get("wakeword_model", "hey_jarvis"), cfg.get("wakeword_threshold", 0.5), device)
    if mode == "enter":
        return EnterTrigger()
    if mode == "push":
        return PushToTalkTrigger(cfg.get("shortcut") or "<cmd_r>", toggle=cfg.get("press", "toggle") == "toggle",
                                 type_hotkey=cfg.get("type_shortcut", "<cmd>+<shift>+<space>") or "")
    try:
        return HotkeyTrigger(cfg.get("hotkey", "<alt_r>"))
    except Exception as e:
        print(f"[trigger] Hotkey unavailable ({e}). Falling back to Enter.")
        return EnterTrigger()


# -- push to talk (v2 default) ------------------------------------------------------
SHORTCUT_PRESETS = {
    "<cmd_r>": "Right Command",
    "<alt_r>": "Right Option",
    "<ctrl_r>": "Right Control",
    "<ctrl>+<alt>+<space>": "Ctrl+Option+Space",
}


class PushToTalkTrigger:
    """A keyboard shortcut instead of a wake word. The mic is closed until you use it.

    Single key (e.g. right Command):
      - tap it (press and release on its own): Samantha listens until you stop talking;
      - hold it: talk while holding, release to send.
      Recording starts at key-down so nothing is cut off. If any other key is pressed while it is
      down (Cmd+C, Cmd+Tab...), it was a normal shortcut: the recording is thrown away.
    Combination (e.g. <ctrl>+<alt>+<space>): works like a tap.

    Toggle (default): a tap starts listening and the next tap stops it, however long you pause in between.
    state: "idle" | "down" | "tap" | "released" (end of a hold) | "stopped" (second tap) | "cancel"
    Needs Accessibility and Input Monitoring for the app running Samantha.
    """

    HOLD_S = 0.35

    def __init__(self, hotkey: str = "<cmd_r>", listener_factory=None, toggle: bool = True,
                 type_hotkey: str = "<cmd>+<shift>+<space>"):
        self.hotkey = hotkey
        self.toggle = toggle   # tap = on, tap again = off (no cut-off when you pause); False = stop at silence
        self.state = "idle"
        self.pressed = threading.Event()   # set at each key-down (ends a follow-up wait)
        self._presses: queue.Queue = queue.Queue()
        self._down_at = 0.0
        self._clean = False
        self.on_press = None
        self.on_any_press = None   # (key, is_stop_key): Esc or the shortcut stop a running UI action (samantha.uiax)
        self.on_type = None        # the type-box shortcut (type_hotkey) was pressed: open the box to type to her
        self.type_hotkey = type_hotkey
        self._type_combo = None
        self.on_escape = None      # (held_long: bool): Esc pressed (False at once), held 1 s (True). Listen-only:
        self._esc_timer = None     # the key still reaches the app in front.
        self.paused = False
        self.ok = False
        self.error: str | None = None
        self._factory = listener_factory
        self._listener = None
        self._setup(hotkey)

    def set_hotkey(self, hotkey: str) -> bool:
        """Switch the shortcut while running (menu bar). True if the new key listener started."""
        old = self._listener
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        self.hotkey, self.state = hotkey, "idle"
        self._setup(hotkey)
        return self.ok

    def _setup(self, hotkey: str) -> None:
        self.ok, self.error = False, None
        listener_factory = self._factory
        try:
            from pynput import keyboard

            if "+" in hotkey:
                self._combo = keyboard.HotKey(keyboard.HotKey.parse(hotkey), self._combo_fired)
                self._target = None
            else:
                self._combo = None
                self._target = getattr(keyboard.Key, hotkey.strip("<>"), None) or keyboard.KeyCode.from_char(
                    hotkey.strip("<>"))
            try:
                self._type_combo = keyboard.HotKey(keyboard.HotKey.parse(self.type_hotkey), self._type_fired) \
                    if self.type_hotkey else None
            except Exception:  # noqa: BLE001  (a bad type_hotkey must not take the talk shortcut down)
                self._type_combo = None
            factory = listener_factory or (lambda **kw: keyboard.Listener(**kw))
            self._listener = factory(on_press=self._on_press, on_release=self._on_release)
            self._listener.daemon = True
            self._listener.start()
            self.ok = True
        except Exception as e:  # no permission / no display
            self.error = str(e)
            print(f"[trigger] Shortcut unavailable ({e}).", flush=True)

    # -- key events (pynput thread) ------------------------------------------------
    def _begin(self) -> None:
        self._down_at = time.perf_counter()
        self.state = "down"
        self.pressed.set()
        self._presses.put(self._down_at)

    def _stop_toggle(self) -> bool:
        """Second press while a tap-recording runs: stop it (toggle). True if it did."""
        if self.state == "voice" or (self.toggle and self.state == "tap"):
            self.state = "stopped"
            return True
        return False

    def _escape_down(self) -> None:
        if self._esc_timer is not None:  # key repeat while held
            return
        self._esc_timer = threading.Timer(1.0, lambda: self.on_escape and self.on_escape(True))
        self._esc_timer.daemon = True
        self._esc_timer.start()
        if self.on_escape is not None:
            try:
                self.on_escape(False)
            except Exception:
                pass

    def _escape_up(self) -> None:
        if self._esc_timer is not None:
            self._esc_timer.cancel()
            self._esc_timer = None

    def _type_fired(self) -> None:
        if self.state == "down":
            self.state = "cancel"  # Right Command was part of the type shortcut: not a recording
        if self.on_type is not None:
            try:
                self.on_type()
            except Exception:  # noqa: BLE001
                pass

    def _on_press(self, key) -> None:
        if self._type_combo is not None:
            self._type_combo.press(self._canonical(key))
        if str(key) == "Key.esc":
            self._escape_down()
        if self.on_any_press is not None:
            try:
                self.on_any_press(key, key == self._target or str(key) in ("Key.esc",))
            except Exception:
                pass
        if self._combo is not None:
            self._combo.press(self._canonical(key))
            return
        if key == self._target:
            if self._stop_toggle():
                return
            if self.state != "down":
                self._clean = True
                self._begin()
        elif self.state == "down":
            self._clean = False
            self.state = "cancel"   # it was Cmd+C or similar, not for Samantha

    def _on_release(self, key) -> None:
        if self._type_combo is not None:
            self._type_combo.release(self._canonical(key))
        if str(key) == "Key.esc":
            self._escape_up()
        if self._combo is not None:
            self._combo.release(self._canonical(key))
            return
        if key == self._target and self.state == "down":
            held = time.perf_counter() - self._down_at
            self.state = "tap" if held < self.HOLD_S else "released"

    def _combo_fired(self) -> None:
        if self._stop_toggle():
            return
        self._begin()
        self.state = "tap"

    def _canonical(self, key):
        try:
            return self._listener.canonical(key)
        except Exception:
            return key

    # -- voice loop side -----------------------------------------------------------
    def wait(self, timeout: float | None = None) -> bool:
        """True when a press started (state is then "down" or later). False on timeout."""
        try:
            self._presses.get(timeout=timeout)
        except queue.Empty:
            return False
        while not self._presses.empty():  # only the latest press counts
            self._presses.get_nowait()
        self.pressed.clear()
        return not self.paused

    def fire(self) -> None:
        """Menu bar "Talk now": like a tap (and stops a running toggle recording)."""
        if self._stop_toggle():
            return
        self._begin()
        self.state = "tap"

    def fire_voice(self) -> None:
        """"Hey Samantha" (samantha.wake): like a tap, but it ends when you stop talking (or on a tap)."""
        self._begin()
        self.state = "voice"

    def held_for(self) -> float:
        return time.perf_counter() - self._down_at

    def describe(self) -> str:
        name = SHORTCUT_PRESETS.get(self.hotkey, self.hotkey)
        if self.toggle:
            return f"Tap {name} to start listening and tap it again when you're done (or hold it while you talk)."
        if "+" in self.hotkey:
            return f"Press {name} and speak."
        return f"Tap {name} and speak, or hold it while you talk."
