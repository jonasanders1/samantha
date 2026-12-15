"""Listening: microphone -> Silero VAD (cut on silence) -> Parakeet (text).

Silero VAD is run straight through onnxruntime on the ONNX file that ships in
the `silero-vad` package, so PyTorch never has to be imported (saves several
hundred MB of RAM).
"""

from __future__ import annotations

import importlib.util
import queue
import threading
import time
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512  # samples per VAD frame at 16 kHz (32 ms)


def _silero_onnx_path() -> str:
    spec = importlib.util.find_spec("silero_vad")  # does not import torch
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("silero-vad is not installed. Run: pip install --no-deps silero-vad")
    path = Path(list(spec.submodule_search_locations)[0]) / "data" / "silero_vad.onnx"
    if not path.exists():
        raise RuntimeError(f"Silero VAD model not found at {path}")
    return str(path)


LEVEL = [0.0]  # loudness of the latest mic frame while recording (read by the menu bar)

class SileroVAD:
    """Speech probability for 512-sample frames of 16 kHz mono float32 audio."""

    CONTEXT = 64

    def __init__(self, model_path: str | None = None):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self.session = ort.InferenceSession(
            model_path or _silero_onnx_path(), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, self.CONTEXT), dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.asarray(frame, dtype=np.float32).reshape(1, -1)
        if x.shape[1] != FRAME:
            raise ValueError(f"VAD frames must be {FRAME} samples")
        x = np.concatenate([self._context, x], axis=1)
        out, self._state = self.session.run(
            None, {"input": x, "state": self._state, "sr": np.array(SAMPLE_RATE, dtype=np.int64)}
        )
        self._context = x[:, -self.CONTEXT :]
        return float(out.reshape(-1)[0])


class Endpointer:
    """Decides when an utterance starts and ends, frame by frame.

    Kept separate from the microphone so it can be unit-tested with any
    probability sequence.
    """

    def __init__(self, threshold=0.5, silence_ms=700, max_seconds=15, no_speech_timeout_s=5, pre_roll_ms=300,
                 min_speech_ms=0):
        frame_ms = FRAME / SAMPLE_RATE * 1000
        self.min_start = max(1, int(round(min_speech_ms / frame_ms)))  # speech this long before it counts as started
        self._run = 0
        self.threshold = threshold
        self.silence_frames = int(silence_ms / frame_ms)
        self.max_frames = int(max_seconds * 1000 / frame_ms)
        self.no_speech_frames = int(no_speech_timeout_s * 1000 / frame_ms)
        self.pre_roll = int(pre_roll_ms / frame_ms)
        self.frames: list[np.ndarray] = []
        self.started = False
        self.silent = 0
        self.n = 0

    def push(self, frame: np.ndarray, prob: float) -> str:
        """Returns 'waiting', 'speech', 'done' or 'timeout'."""
        self.n += 1
        self.frames.append(frame)
        speaking = prob >= self.threshold
        if not self.started:
            self._run = self._run + 1 if speaking else 0
            if self._run >= self.min_start:  # a breath or the end of "...tha" is too short to count
                self.started = True
                self.frames = self.frames[-(self.pre_roll + self._run) :]  # keep audio just before speech
            else:
                self.frames = self.frames[-(self.pre_roll + self._run) :]
                return "timeout" if self.n >= self.no_speech_frames else "waiting"
        self.silent = 0 if speaking else self.silent + 1
        if self.silent >= self.silence_frames or self.n >= self.max_frames:
            return "done"
        return "speech"

    def audio(self) -> np.ndarray:
        return np.concatenate(self.frames) if self.frames else np.zeros(0, dtype=np.float32)


class WakeDetector:
    """openWakeWord's "hey jarvis" model run on the same microphone frames as the VAD.

    It hears the name in the audio itself, so it still works when the speech
    model drops or mishears "Samantha". Scores are kept with timestamps so the
    caller can ask "did it fire during, or just before, this utterance?".
    """

    CHUNK = 1280  # 80 ms at 16 kHz

    def __init__(self, model_name: str = "hey_jarvis"):
        import openwakeword
        from openwakeword.model import Model

        try:
            self.model = Model(wakeword_models=[model_name], inference_framework="onnx")
        except Exception:
            openwakeword.utils.download_models([model_name])
            self.model = Model(wakeword_models=[model_name], inference_framework="onnx")
        self.name = model_name
        self._buf = np.zeros(0, dtype=np.int16)
        self.history: list[tuple[float, float]] = []  # (time, score)

    def feed(self, frame: np.ndarray, now: float | None = None) -> float:
        """Add float32 audio; returns the latest score (0.0 until a full chunk is in)."""
        pcm = np.clip(np.asarray(frame) * 32768.0, -32768, 32767).astype(np.int16)
        self._buf = np.concatenate([self._buf, pcm])
        score = 0.0
        now = time.perf_counter() if now is None else now
        while len(self._buf) >= self.CHUNK:
            chunk, self._buf = self._buf[: self.CHUNK], self._buf[self.CHUNK :]
            score = float(max(self.model.predict(chunk).values(), default=0.0))
            self.history.append((now, score))
        cutoff = now - 30
        if self.history and self.history[0][0] < cutoff:
            self.history = [h for h in self.history if h[0] >= cutoff]
        return score

    def max_between(self, start: float, end: float) -> float:
        return max((s for t, s in self.history if start <= t <= end), default=0.0)


class Listener:
    """Records one utterance from the microphone and transcribes it."""

    def __init__(self, cfg: dict):
        self._stt_lock = threading.Lock()
        self.live_frames = None
        self.cfg = cfg
        self.vad = SileroVAD()
        from .sensitivity import SENS

        self.sens = SENS  # mic sensitivity: level gate + thresholds (menu slider)
        self.model = None
        self.last_peak = 0.0
        self.wake: WakeDetector | None = None
        self.source = None  # EchoCancelledMic, or None for the plain microphone (sounddevice)
        self.on_listen = None  # on_listen(True/False) around each recording (optional ducking of the Mac's sound)

    def load(self) -> None:
        from parakeet_mlx import from_pretrained

        self.model = from_pretrained(self.cfg["model"])
        # Warm up the Metal kernels with half a second of silence.
        self.transcribe(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))
        if self.cfg.get("norwegian_model"):
            threading.Thread(target=self._load_norwegian_quietly, daemon=True, name="stt-no").start()

    def _load_norwegian_quietly(self) -> None:
        try:
            with self._stt_lock:
                self.load_norwegian()
            import sys  # the loader runs inside main._quiet: write past its redirect

            print(f"[stt] Norwegian model ready: {self.cfg['norwegian_model']}", file=sys.__stdout__, flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[stt] Norwegian model not loaded: {e!r}"[:200], flush=True)

    def record(self, on_start=None, abort=None, idle_s: float | None = None, on_wake=None,
               wake_level: float = 0.5, conversational: bool = False) -> tuple[np.ndarray, dict]:
        """Block until one utterance is captured. Returns (audio, timings).

        Before anyone starts talking, it gives up (timings["aborted"]) when the abort event is set or after
        idle_s seconds, so the caller can deliver news or ask a question. on_wake(score) is called when the
        wake word is heard (used to interrupt Samantha while it speaks)."""
        import sounddevice as sd

        frames: queue.Queue[np.ndarray] = queue.Queue()

        self.last_peak = 0.0  # loudest sample in this recording; 0.0 means the mic gave pure silence

        def callback(indata, n, t, status):  # runs on the audio thread
            frames.put(indata[:, 0].copy())

        ep = Endpointer(
            self.sens.vad, self.cfg["silence_ms"], self.cfg["max_seconds"], self.cfg["no_speech_timeout_s"]
        ) if not conversational else self.voice_endpointer(idle_s or self.cfg["no_speech_timeout_s"])
        self.vad.reset()
        timings: dict[str, float] = {}
        stream = self.source.stream(callback) if self.source is not None else sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=FRAME, device=self.cfg.get("input_device"),
            callback=callback,
        )
        t_open = time.perf_counter()
        woke = False
        self._listening(True)
        try:
            return self._record_loop(stream, frames, ep, timings, t_open, abort, idle_s, on_wake, wake_level, on_start)
        finally:
            self._listening(False)

    def _listening(self, on: bool) -> None:
        if self.on_listen is not None:
            try:
                self.on_listen(on)
            except Exception as e:  # pragma: no cover
                print(f"[stt] {e}", flush=True)

    def _record_loop(self, stream, frames, ep, timings, t_open, abort, idle_s, on_wake, wake_level, on_start):
        woke = False
        with stream:
            while True:
                try:
                    frame = frames.get(timeout=0.1)
                except queue.Empty:
                    frame = None
                if not ep.started and ((abort is not None and abort.is_set()) or
                                       (idle_s is not None and time.perf_counter() - t_open > idle_s)):
                    timings["aborted"] = 1.0
                    break
                if frame is None:
                    continue
                self.last_peak = max(self.last_peak, float(np.abs(frame).max()))
                if self.wake is not None:
                    score = self.wake.feed(frame)
                    if on_wake is not None and score >= wake_level and not woke:
                        woke = True
                        on_wake(score)
                state = ep.push(frame, self._gate(frame, self.vad(frame)))
                if state == "speech" and "speech_start" not in timings:
                    timings["speech_start"] = time.perf_counter()
                    if on_start:
                        on_start()
                if state in ("done", "timeout"):
                    break
        timings["vad_end"] = time.perf_counter()
        if "aborted" in timings:
            return np.zeros(0, dtype=np.float32), timings
        if self.wake is not None and "speech_start" in timings:
            # The name may come just before the VAD fires ("Samantha ... play"), so look back 1.5 s.
            timings["wake"] = self.wake.max_between(timings["speech_start"] - 1.5, timings["vad_end"])
        return (ep.audio() if ep.started else np.zeros(0, dtype=np.float32)), timings

    def record_ptt(self, trigger, max_s: float = 60.0) -> tuple[np.ndarray | None, dict]:
        self._listening(True)
        try:
            return self._record_ptt(trigger, max_s)
        finally:
            self._listening(False)

    def _record_ptt(self, trigger, max_s: float = 60.0) -> tuple[np.ndarray | None, dict]:
        """Record from key-down. Hold: until release. Tap: until you stop talking, or with a toggle trigger
        until the next tap (no silence cut-off). None if it was Cmd+C etc. timings["max"] if max_s hit."""
        import sounddevice as sd

        frames: queue.Queue[np.ndarray] = queue.Queue()
        voice = trigger.state == "voice"
        ep = self.voice_endpointer() if voice else Endpointer(self.sens.vad, self.cfg["silence_ms"],
                                                              self.cfg["max_seconds"], self.cfg["no_speech_timeout_s"])
        probs: list[float] = []
        self.vad.reset()
        allf: list[np.ndarray] = []
        self.live_frames = allf  # read by the live transcript while recording
        timings: dict[str, float] = {"speech_start": time.perf_counter()}
        self.last_peak = 0.0
        stream = self.source.stream(lambda d, n, t, st: frames.put(d[:, 0].copy())) if self.source is not None \
            else sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=FRAME,
                                device=self.cfg.get("input_device"),
                                callback=lambda d, n, t, st: frames.put(d[:, 0].copy()))
        result: np.ndarray | None = None
        wake = getattr(self, "voice_wake", None)
        pre = wake.take_preroll() if wake is not None else None
        if pre is not None and len(pre):  # what you said right after "Hey Samantha" while it was checked
            tail = int(getattr(wake, "tail_chunks", 0) * 1280 * 1.25)  # the end of "...tha": never the start
            for i in range(0, len(pre) - FRAME + 1, FRAME):
                f = pre[i:i + FRAME]
                allf.append(f)
                p = self._gate(f, self.vad(f))
                ep.push(f, 0.0 if i < tail else p)
        with stream:
            while True:
                try:
                    frame = frames.get(timeout=0.05)
                except queue.Empty:
                    frame = None
                state = trigger.state
                if state == "cancel":
                    result = None
                    break
                if frame is not None:
                    allf.append(frame)
                    self.last_peak = max(self.last_peak, float(np.abs(frame).max()))
                    LEVEL[0] = float(np.sqrt(np.mean(frame * frame)))  # for the menu bar's voice bars
                    p = self.vad(frame)
                    probs.append(p)
                    vstate = ep.push(frame, self._gate(frame, p))
                else:
                    vstate = None
                if state == "released":  # end of a hold: everything said while holding
                    while not frames.empty():
                        allf.append(frames.get_nowait())
                    result = np.concatenate(allf) if allf else np.zeros(0, dtype=np.float32)
                    break
                if state == "stopped":  # toggle: the second tap ends it
                    while not frames.empty():
                        allf.append(frames.get_nowait())
                    result = np.concatenate(allf) if allf else np.zeros(0, dtype=np.float32)
                    break
                if (state == "voice" or (state == "tap" and not getattr(trigger, "toggle", False))) \
                        and vstate in ("done", "timeout"):
                    result = ep.audio() if ep.started else np.zeros(0, dtype=np.float32)
                    break
                if len(allf) * FRAME >= max_s * SAMPLE_RATE:
                    result = np.concatenate(allf)
                    timings["max"] = 1.0
                    break
        self.live_frames = None
        timings["vad_end"] = time.perf_counter()
        if trigger.state in ("released", "stopped", "tap") and result is not None:  # you pressed the shortcut
            self.sens.learn_voice(allf[-len(probs):] if probs else [], probs)
        if trigger.state in ("tap", "voice", "stopped", "released", "cancel"):
            trigger.state = "idle"  # so the next press starts a new recording
        return result, timings

    def _gate(self, frame: np.ndarray, p: float) -> float:
        """The sensitivity gate, counting how much of the speech was loud enough (see loud_fraction)."""
        g = self.sens.gate(frame, p)
        if p >= self.sens.vad:
            self._speech_n = getattr(self, "_speech_n", 0) + 1
            self._loud_n = getattr(self, "_loud_n", 0) + (g >= self.sens.vad)
        return g

    def take_loud_fraction(self) -> float | None:
        """Of the speech in the last recording, how much passed the mic-sensitivity line (None: too little)."""
        n, k = getattr(self, "_speech_n", 0), getattr(self, "_loud_n", 0)
        self._speech_n = self._loud_n = 0
        return k / n if n >= 8 else None

    def voice_endpointer(self, grace_s: float | None = None) -> Endpointer:
        """Hands-free turns ("Hey Samantha", replies after she answers): wait up to grace_s for you to start,
        need a quarter second of real speech to start (not a breath or the tail of her name), and a longer
        pause before it ends, so thinking for a moment doesn't cut you off."""
        c = self.cfg
        return Endpointer(self.sens.vad, max(int(c.get("silence_ms", 700)), int(c.get("voice_silence_ms", 1000))),
                          c["max_seconds"], grace_s or float(c.get("voice_grace_s", 5)),
                          min_speech_ms=int(c.get("voice_min_speech_ms", 250)))

    def transcribe(self, audio: np.ndarray) -> str:
        with self._stt_lock:
            return self._transcribe(audio)

    def transcribe_partial(self, max_s: float = 25.0) -> str | None:
        """What has been said so far in the recording running now (the last max_s seconds). None if not
        recording or the model is busy (never makes the final transcription wait)."""
        frames = getattr(self, "live_frames", None)
        if not frames or self.model is None:
            return None
        audio = np.concatenate(list(frames))[-int(max_s * SAMPLE_RATE):]
        if len(audio) < SAMPLE_RATE // 2 or not self._stt_lock.acquire(blocking=False):
            return None
        try:
            return self._transcribe(audio)
        finally:
            self._stt_lock.release()

    def _transcribe(self, audio: np.ndarray) -> str:
        if self.model is None:
            self.load()
        if len(audio) < SAMPLE_RATE // 4:  # under 250 ms: nothing useful
            return ""
        import mlx.core as mx
        from parakeet_mlx.audio import get_logmel

        # Must stay float32: get_logmel views the complex STFT as the input
        # dtype, so bfloat16 input doubles the frequency bins (514 instead of
        # 257) and the filterbank matmul fails. Parakeet's own loader uses float32.
        parts, conf = [], []
        for piece in split_long(audio):  # long toggle recordings: ~45 s pieces cut at quiet moments
            if len(piece) < SAMPLE_RATE // 4:
                continue
            x = mx.array(piece.astype(np.float32))
            mel = get_logmel(x, self.model.preprocessor_config)
            r = self.model.generate(mel)[0]
            parts.append(r.text.strip())
            conf += [t.confidence for s in r.sentences for t in s.tokens if getattr(t, "confidence", None) is not None]
        self.last_language, self.last_confidence = "en", (sum(conf) / len(conf) if conf else None)
        norsk = self._norwegian(audio, self.last_confidence)
        if norsk:
            self.last_language = "no"
            print(f"[stt] Norwegian (Parakeet confidence {self.last_confidence:.2f})", flush=True)
            return norsk
        from . import cleanup, vocabulary

        text = vocabulary.correct(" ".join(p for p in parts if p).strip())
        return cleanup.clean(text) if self.cfg.get("cleanup", True) else text

    # --- Norwegian ------------------------------------------------------------------------------------------------
    # Parakeet is English only: on Norwegian speech it writes made-up English with low confidence (0.74-0.88 on
    # the test clips, against 0.99 for English). Below stt.norwegian_below, NB-Whisper (the National Library's
    # Norwegian Whisper) hears it again; its text is kept if it reads as Norwegian. NB-Whisper turns English
    # into Norwegian, so it never runs on confident English.
    norwegian_model = None
    last_language = "en"
    last_confidence: float | None = None

    def _norwegian(self, audio: np.ndarray, confidence: float | None) -> str | None:
        name = self.cfg.get("norwegian_model")
        if not name or confidence is None or confidence >= float(self.cfg.get("norwegian_below", 0.93)):
            return None
        try:
            if self.norwegian_model is None:
                self.load_norwegian()
            from . import language, vocabulary

            hint = ", ".join(sorted(vocabulary.load())[:40])  # names it should spell right (Fiken, Linear...)
            r = self.norwegian_model.generate(audio.astype(np.float32), language="no", return_timestamps=False,
                                              initial_prompt=hint or None, verbose=None)
            text = (r.text or "").strip()
            return text if text and language.is_norwegian(text) else None
        except Exception as e:  # noqa: BLE001 - fall back to the English transcript
            print(f"[stt] Norwegian model failed: {e!r}"[:200], flush=True)
            return None

    def load_norwegian(self) -> None:
        """Load NB-Whisper (about 1 GB) and warm it up. Called in the background at start."""
        name = self.cfg.get("norwegian_model")
        if not name or self.norwegian_model is not None:
            return
        import warnings

        from mlx_audio.stt import load as load_stt

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = load_stt(name)
            m.generate(np.zeros(SAMPLE_RATE // 2, dtype=np.float32), language="no", return_timestamps=False)
        self.norwegian_model = m

    def transcribe_start(self, audio: np.ndarray, seconds: float = 2.5) -> str:
        """Transcribe only the first seconds: enough to hear "Samantha, ..." at the start, cheap for background talk."""
        return self.transcribe(audio[: int(seconds * SAMPLE_RATE)])

    def listen(self, on_start=None) -> tuple[str, dict]:
        audio, timings = self.record(on_start)
        text = self.transcribe(audio)
        timings["stt_end"] = time.perf_counter()
        return text, timings


def split_long(audio: np.ndarray, chunk_s: float = 45.0, search_s: float = 8.0) -> list[np.ndarray]:
    """Split audio longer than chunk_s into pieces, each cut at the quietest 100 ms near its end."""
    n, step = len(audio), int(chunk_s * SAMPLE_RATE)
    if n <= step + SAMPLE_RATE * 5:
        return [audio]
    out, start, win = [], 0, SAMPLE_RATE // 10
    while n - start > step + SAMPLE_RATE * 5:
        lo, hi = start + step - int(search_s * SAMPLE_RATE), start + step
        seg = audio[lo:hi]
        k = len(seg) // win
        energy = (seg[: k * win].reshape(k, win) ** 2).mean(axis=1)
        cut = lo + int(np.argmin(energy)) * win + win // 2
        out.append(audio[start:cut])
        start = cut
    out.append(audio[start:])
    return out
