"""Say "Hey Samantha": a small always-on detector, checked by the speech model, then the normal listening turn.

How it works (the same idea as Siri's two stages):
  1. A tiny classifier (samantha/models/hey_samantha.npz) on openWakeWord's speech features scores the mic every 80 ms. Nothing else
     runs: no speech model, no Claude. About 1-3 % of one core.
  2. When it fires, Parakeet (already loaded for the shortcut) transcribes the last ~2 s and her name has to be
     in it. Only then the chime plays and the listening window opens, exactly like a Right Command tap,
     ending when you stop talking (or on a tap).
  The detector ignores what is said while Samantha talks or listens. Turned off or paused, the mic is closed
  (no orange dot).
"""

from __future__ import annotations

import difflib
import queue
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from .sensitivity import SENS

SAMPLE_RATE = 16000
CHUNK = 1280  # 80 ms
MODEL = Path(__file__).resolve().parent / "models" / "hey_samantha.npz"


_CYRILLIC = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                     ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s",
                      "t", "u", "f", "h", "ts", "ch", "sh", "sh", "", "y", "", "e", "yu", "ya"]))


def _latin(text: str) -> str:
    """The speech model sometimes writes the name in Cyrillic ("Хей, Саманта"): spell it in Latin letters."""
    import unicodedata

    t = "".join(_CYRILLIC.get(c, c) for c in text.lower())
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()


def heard_name(text: str, names: list[str], fuzzy: float = 0.86) -> bool:
    """Is her name in this transcript? "Hey Samantha." yes; "Hey, Samanta" / "Саманта" yes; "hey Santa" no."""
    words = [re.sub(r"[^a-z]", "", w) for w in _latin(text).split()]
    words = [w for w in words if w]
    targets = [n.lower() for n in names] or ["samantha"]
    for i, w in enumerate(words):
        for cand in (w, w + (words[i + 1] if i + 1 < len(words) else "")):  # "sam antha"
            if cand in targets or max(difflib.SequenceMatcher(None, cand, t).ratio() for t in targets) >= fuzzy:
                return True
            # run together with the greeting: "heisomanta", "eisamanta"
            if any(len(cand) > len(t) and difflib.SequenceMatcher(None, cand[-len(t):], t).ratio() >= 0.85
                   for t in targets):
                return True
    return False


def _oww_models() -> Path:
    """openWakeWord's feature models, found without importing the package (its import pulls in ~90 MB)."""
    import importlib.util

    spec = importlib.util.find_spec("openwakeword")
    return Path(list(spec.submodule_search_locations)[0]) / "resources" / "models"


class LeanFeatures:
    """openWakeWord's streaming speech features (melspectrogram -> 96-d embedding every 80 ms), the same maths as
    openwakeword.utils.AudioFeatures for whole 80 ms chunks, using only onnxruntime."""

    def __init__(self):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        d = _oww_models()
        self.mel = ort.InferenceSession(str(d / "melspectrogram.onnx"), sess_options=opts,
                                        providers=["CPUExecutionProvider"])
        self.emb = ort.InferenceSession(str(d / "embedding_model.onnx"), sess_options=opts,
                                        providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self.raw = np.zeros(0, dtype=np.int16)
        self.melbuf = np.ones((76, 32), dtype=np.float32)
        self.feats = np.zeros((0, 96), dtype=np.float32)
        noise = np.random.default_rng(0).integers(-1000, 1000, CHUNK * 25).astype(np.int16)
        for i in range(0, len(noise), CHUNK):  # start from noise, like openWakeWord does
            self(noise[i:i + CHUNK])

    def __call__(self, chunk: np.ndarray) -> None:
        self.raw = np.concatenate([self.raw, chunk])[-(CHUNK + 480):]
        if len(self.raw) < 400:
            return
        spec = np.squeeze(self.mel.run(None, {"input": self.raw[None, :].astype(np.float32)})[0]) / 10 + 2
        self.melbuf = np.vstack([self.melbuf, spec])[-76:]
        e = self.emb.run(None, {"input_1": self.melbuf.astype(np.float32)[None, :, :, None]})[0].reshape(1, 96)
        self.feats = np.vstack([self.feats, e])[-32:]

    def get_features(self, n: int = 16) -> np.ndarray:
        return self.feats[-n:][None, :, :].astype(np.float32)


class WakeModel:
    """Stage 1: openWakeWord's speech features + the small "hey samantha" network (numpy, trained by
    scripts/wakeword/train.py). feed() float32 frames, returns the newest score (0..1)."""

    def __init__(self, path: str | Path = MODEL):
        w = np.load(path, allow_pickle=False)
        self.w = {k: w[k] for k in w.files}
        self.frames = int(self.w.pop("frames"))
        self.features = LeanFeatures()
        self._fresh()

    def score(self, emb: np.ndarray) -> float:
        """emb: (frames, 96) embeddings -> probability of "hey samantha" at the end."""
        w = self.w
        h = emb.reshape(-1) @ w["w1"].T + w["b1"]
        h = (h - h.mean()) / np.sqrt(h.var() + 1e-5) * w["g"] + w["beta"]
        h = np.maximum(h, 0) @ w["w2"].T + w["b2"]
        z = float((np.maximum(h, 0) @ w["w3"].T + w["b3"])[0])
        return 1.0 / (1.0 + np.exp(-z))

    # Sleep through quiet: the features only run while there is sound clearly above the room's noise floor.
    GATE_DB = 9.0           # this much above the noise floor wakes the detector
    MIN_LEVEL = 0.002       # ~ -54 dBFS: below this it is always quiet
    HANGOVER = 20           # chunks (1.6 s) it keeps running after the last loud one
    CATCH_UP = 25           # chunks (2.0 s) of the quiet ring it replays when waking, so "Hey" isn't lost

    def _fresh(self) -> None:
        self._buf = np.zeros(0, dtype=np.int16)
        self._ring: deque = deque(maxlen=self.CATCH_UP)
        self._floor = None
        self._hot = 0
        self.awake = False
        self.chunks = 0
        self.computed = 0

    def _run_chunk(self, chunk: np.ndarray) -> float:
        self.features(chunk)
        self.computed += 1
        return self.score(self.features.get_features(self.frames)[0])

    def feed(self, frame: np.ndarray) -> float:
        pcm = np.clip(np.asarray(frame, dtype=np.float32) * 32768.0, -32768, 32767).astype(np.int16)
        self._buf = np.concatenate([self._buf, pcm])
        score = 0.0
        while len(self._buf) >= CHUNK:
            chunk, self._buf = self._buf[:CHUNK], self._buf[CHUNK:]
            self.chunks += 1
            rms = float(np.sqrt(np.mean((chunk.astype(np.float32) / 32768) ** 2))) + 1e-7
            if self._floor is None:
                self._floor = rms
            # the floor follows quiet quickly and loud slowly (so speech doesn't become "the floor")
            self._floor = rms if rms < self._floor else self._floor * 1.003
            loud = rms > max(self.MIN_LEVEL, self._floor * 10 ** (self.GATE_DB / 20))
            self._hot = self.HANGOVER if loud else max(0, self._hot - 1)
            if not self.awake and self._hot:
                self.awake = True
                for old in self._ring:  # the start of the phrase, said just before it got loud enough
                    self._run_chunk(old)
                self._ring.clear()
            if self.awake:
                score = max(score, self._run_chunk(chunk))
                if not self._hot:
                    self.awake = False
            else:
                self._ring.append(chunk)
        return score

    def reset(self) -> None:
        self.features.reset()
        self._fresh()


def loudest(audio: np.ndarray, frame: int = 512) -> float:
    """The level of the loudest stretch (90th percentile of 32 ms frames), dBFS: how loud the speech itself was."""
    from .sensitivity import db

    lv = [db(audio[i:i + frame]) for i in range(0, len(audio) - frame + 1, frame)]
    return float(np.percentile(lv, 90)) if lv else -180.0


class VoiceWake:
    """Runs stage 1 on its own mic stream and opens a listening turn through `trigger.fire_voice()`.

    busy(): True while Samantha talks or already listens (the detector's hits are ignored then).
    verify(audio) -> str: stage 2 transcription (None = skip the check).
    """

    def __init__(self, trigger, names: list[str], threshold: float = 0.5, verify=None, busy=None,
                 refractory_s: float = 2.0, device=None, model_factory=None, stream_factory=None, log=print):
        self.trigger = trigger
        self.names = names
        self.threshold = threshold
        self.verify = verify
        self.busy = busy or (lambda: False)
        self.refractory_s = refractory_s
        self.device = device
        self._model_factory = model_factory or WakeModel
        self._stream_factory = stream_factory
        self.log = log
        self.enabled = False
        self.paused_until = 0.0
        self.model = None
        self._stream = None
        self._frames: queue.Queue = queue.Queue(maxsize=200)
        self._ring: deque = deque(maxlen=int(2.5 * SAMPLE_RATE / CHUNK))
        self._last_fire = 0.0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.preroll: list[np.ndarray] | None = None   # audio after the wake word, until the turn's mic is open
        self.fired = 0
        self.rejected = 0
        self.tail_chunks = 4
        self.use_sensitivity = False  # threshold and level bar come from the mic sensitivity setting

    # -- control ------------------------------------------------------------------
    def set_enabled(self, on: bool) -> None:
        with self._lock:
            self.enabled = on
            self.paused_until = 0.0
        self._apply()

    def pause(self, seconds: float) -> None:
        with self._lock:
            self.paused_until = time.time() + seconds
        self._apply()

    @property
    def active(self) -> bool:
        return self.enabled and time.time() >= self.paused_until

    def _apply(self) -> None:
        if self.active:
            self._open()
        else:
            self._close()

    def _open(self) -> None:
        if self._stream is not None:
            return
        if self.model is None:
            self.model = self._model_factory()
        self.model.reset()
        if self._stream_factory:
            self._stream = self._stream_factory(self._on_audio)
        else:
            import sounddevice as sd

            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=CHUNK,
                                          device=self.device, callback=lambda d, n, t, st: self._on_audio(d[:, 0]))
        self._stream.start()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True, name="voice-wake")
            self._thread.start()
        self.log("[wake] listening for \"Hey Samantha\"")

    def _close(self) -> None:
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
            self.log("[wake] mic closed" + (" (paused)" if self.enabled else ""))

    def stop(self) -> None:
        self.enabled = False
        self._close()

    # -- audio --------------------------------------------------------------------
    def _on_audio(self, frame: np.ndarray) -> None:
        try:
            self._frames.put_nowait(np.array(frame, dtype=np.float32, copy=True))
        except queue.Full:
            pass

    def take_preroll(self) -> np.ndarray | None:
        """Audio said right after "Hey Samantha" while the check ran; stops collecting."""
        p, self.preroll = self.preroll, None
        return np.concatenate(p) if p else None

    def _run(self) -> None:
        while True:
            try:
                frame = self._frames.get(timeout=0.5)
            except queue.Empty:
                if self._stream is None and not self.enabled:
                    return
                if self.enabled and not self.active and self._stream is not None:
                    self._close()  # a pause began
                elif self.active and self._stream is None:
                    self._open()   # a pause ended
                continue
            if self.preroll is not None:
                self.preroll.append(frame)
            self._ring.append(frame)
            if self.model is None:
                continue
            SENS.observe(frame)
            score = self.model.feed(frame)
            ch = getattr(self.model, "chunks", 0)
            if ch and ch % 3750 == 0:  # every 5 minutes: how much of the time the detector actually ran
                self.log(f"[wake] detector ran {100 * self.model.computed / ch:.0f}% of the time "
                         f"({self.fired} wakes, {self.rejected} rejected by the name check)")
            if score >= (SENS.wake if self.use_sensitivity else self.threshold):
                self.on_detect(score)
            if self.enabled and not self.active:
                self._close()

    def on_detect(self, score: float) -> bool:
        now = time.perf_counter()
        if now - self._last_fire < self.refractory_s or self.busy() or getattr(self.trigger, "state", "idle") != "idle":
            return False
        self._last_fire = now
        self.preroll = []
        for _ in range(self.tail_chunks):  # the end of "...tha" is often still coming: take 0.3 s more
            try:
                f = self._frames.get(timeout=0.2)
            except queue.Empty:
                break
            self._ring.append(f)
            self.preroll.append(f)
        audio = np.concatenate(list(self._ring)) if self._ring else np.zeros(0, dtype=np.float32)
        if self.use_sensitivity and len(audio):
            level = loudest(audio[-int(1.6 * SAMPLE_RATE):])
            if not SENS.loud_enough(level):  # too quiet or not above the room: far away (a TV), not you
                self.preroll = None
                self.rejected += 1
                self.log(f"[wake] {score:.2f} but too quiet or far ({level:.0f} dB, needs {SENS.bar():.0f} dB "
                         f"at sensitivity {SENS.profile().label}), ignored")
                return False
        text = None
        if self.verify is not None and len(audio):
            try:
                text = self.verify(audio[-int(2.5 * SAMPLE_RATE):])
            except Exception as e:  # never block the wake word on the check
                self.log(f"[wake] check failed ({e}); accepting")
        if text is not None and not heard_name(text, self.names):
            self.preroll = None
            self.rejected += 1
            self.log(f"[wake] {score:.2f} but heard {text!r}: not her name, ignored")
            return False
        self.fired += 1
        self.log(f"[wake] Hey Samantha ({score:.2f}{', ' + repr(text) if text else ''})")
        self.model.reset()
        self.trigger.fire_voice()
        return True
