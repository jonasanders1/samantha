"""Speaking: Kokoro-82M through mlx-audio, streamed sentence by sentence.

Two threads form a small pipeline: one turns sentences into audio while the
other plays the previous sentence, so speech starts after the first sentence
instead of after the whole reply.

Engines: kokoro, mlx (any mlx-audio model, such as Chatterbox), and system: a macOS voice you downloaded in
System Settings > Accessibility > Spoken Content > System Voice > Manage Voices, such as "Evan (Enhanced)".
The system engine renders each sentence with `say -o` and plays it through the same player, so interrupting,
the live window and echo cancelling work as with the other voices. If a voice can't be loaded, the built-in
macOS `say` command is used instead, so Orbit still talks.

Playback runs in a separate process (orbit/player.py: one output stream that stays open) rather than a
sounddevice callback in this process: the speech models and echo cancelling run Python code here, and a starved
in-process audio callback crackles. Chunks are trimmed of the model's own silence and joined with a short natural
pause, so it speaks in one flow (per-sentence afplay added ~0.8 s plus ~0.45 s of silence between sentences).
If the player can't start, each chunk is played with afplay as before.
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np

_STOP = object()


class Speaker:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.model = None
        self.sample_rate = 24000
        self.engine = cfg.get("engine", "kokoro")
        self._text_q: queue.Queue = queue.Queue()
        self._audio_q: queue.Queue = queue.Queue(maxsize=4)
        self._pending = 0
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self._interrupt = threading.Event()
        self._gen = 0  # bumped by stop(): queued speech from before is dropped
        self.history: list[tuple[float, str]] = []  # (time, text) of what was spoken, to recognise our own echo
        self.first_audio_at: float | None = None
        self.on_play = None  # called with each sentence's text when its audio starts (the live window)
        self.on_idle = None  # called when the last queued sentence has finished playing
        self._proc: subprocess.Popen | None = None
        self._player: subprocess.Popen | None = None
        self._player_lock = threading.Lock()
        self._chunks: dict[int, str] = {}  # chunk id -> text, while queued in the player
        self._next_id = 0
        self._tmpdir = tempfile.mkdtemp(prefix="orbit-tts-")
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    def load(self) -> None:
        if self.engine == "system":
            self.sample_rate = SYSTEM_RATE
            if not voice_installed(self.cfg.get("voice")):
                print(f"[tts] macOS voice {self.cfg.get('voice')!r} isn't installed. Download it in System Settings >"
                      " Accessibility > Spoken Content > System Voice > Manage Voices. Using the default voice.")
                self.engine = "say"
            elif self.cfg.get("continuous", True):
                self._start_player()
            return
        if self.engine not in ("kokoro", "mlx"):
            return
        try:
            os.environ.setdefault("TQDM_DISABLE", "1")  # no progress bars in the log for every sentence
            from mlx_audio.tts.utils import load_model

            self.model = load_model(self.cfg["model"])
            _silence_model_prints(self.model)
            self.sample_rate = getattr(self.model, "sample_rate", 24000)
            self._synth("Ready.")  # warm up Metal kernels
        except Exception as e:  # pragma: no cover - depends on the Mac
            print(f"[tts] Kokoro failed to load ({e}). Falling back to macOS 'say'.")
            self.engine = "say"
        if self.cfg.get("continuous", True):
            self._start_player()

    def _start_player(self) -> None:
        import sys
        from pathlib import Path

        try:
            p = subprocess.Popen([sys.executable, "-m", "orbit.player", str(self.sample_rate)],
                                 cwd=str(Path(__file__).resolve().parent.parent), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            if p.stdout.readline().strip() != b"ready":
                raise RuntimeError("player didn't start")
        except Exception as e:  # pragma: no cover - depends on the Mac
            print(f"[tts] continuous player unavailable ({e}); using afplay per sentence.")
            return
        self._player = p
        threading.Thread(target=self._player_events, args=(p,), daemon=True, name="tts-player").start()

    def _player_events(self, p: subprocess.Popen) -> None:
        for line in p.stdout:
            what, _, cid = line.decode(errors="replace").strip().partition(" ")
            try:
                cid = int(cid)
            except ValueError:
                continue
            if what == "start":
                text = self._chunks.get(cid, "")
                if self.first_audio_at is None:
                    self.first_audio_at = time.perf_counter()
                if self.on_play:
                    try:
                        self.on_play(text)
                    except Exception:
                        pass
            elif what == "end" and self._chunks.pop(cid, None) is not None:
                self._done()
        if self._player is p:  # the player died: finish what was queued and fall back to afplay
            self._player = None
            for cid in list(self._chunks):
                if self._chunks.pop(cid, None) is not None:
                    self._done()

    def _send(self, data: bytes) -> bool:
        p = self._player
        if p is None:
            return False
        try:
            with self._player_lock:
                p.stdin.write(data)
            return True
        except OSError:
            return False

    # -- public API -------------------------------------------------------
    @property
    def tags(self) -> bool:
        """Does this voice perform [chuckle] and [laugh]? Only Chatterbox Turbo (orbit/fillers.py)."""
        model = str(self.cfg.get("model") or "").lower()
        return self.engine == "mlx" and "chatterbox" in model and "turbo" in model

    def speak(self, sentence: str) -> None:
        from . import fillers, transcript

        sentence = sentence.strip()
        shown = fillers.plain(sentence).strip()  # the transcript, live window and echo check never see a tag
        if not shown:
            if self.tags and fillers.sound_only(sentence):  # a laugh on its own, asked for: heard, not shown
                self._queue(sentence)
            return
        self.history = (self.history + [(time.perf_counter(), shown)])[-20:]
        transcript.orbit(shown)
        min_words = int(self.cfg.get("clause_split_words", 0) or 0)
        if min_words and self.engine == "mlx":
            # Slow voices: speak "Hi, the fix is done:" while "all tests pass" is still being made.
            for part in split_clauses(sentence, min_words):
                self._queue(part)
            return
        self._queue(sentence)

    def _queue(self, sentence: str) -> None:
        from . import fillers

        with self._lock:
            self._pending += 1
            self._idle.clear()
        self._text_q.put((self._gen, fillers.for_voice(sentence, self.tags), fillers.plain(sentence)))

    def wait(self) -> None:
        """Block until everything queued has been spoken."""
        self._idle.wait()

    def stop(self) -> None:
        """Cut speech off now (for interruptions). Anything queued before this is dropped; speak() after it plays."""
        if self.speaking:
            from . import transcript

            transcript.note("interrupted")
        self._gen += 1
        self._interrupt.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
        self._send(b"C")

    def reset_timer(self) -> None:
        self.first_audio_at = None
        self._interrupt.clear()

    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    # -- worker threads ---------------------------------------------------
    def _gen_args(self, text: str) -> dict:
        if self.engine == "kokoro":
            return {"text": text, "voice": self.cfg.get("voice", "af_heart"), "speed": self.cfg.get("speed", 1.0),
                    "lang_code": self.cfg.get("lang_code", "a")}
        args = {"text": text}  # any other mlx-audio model (Pocket TTS, Chatterbox, Soprano...)
        if self.cfg.get("voice"):
            args["voice"] = self.cfg["voice"]
        return args

    def _synth(self, text: str) -> np.ndarray:
        if self.engine == "system":
            return system_synth(text, self.cfg.get("voice"), self.cfg.get("rate"), self._tmpdir)
        chunks = [
            np.asarray(r.audio, dtype=np.float32)
            for r in self.model.generate(**self._gen_args(text))
        ]
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

    def _synth_loop(self) -> None:
        while True:
            gen, said, text = self._text_q.get()  # said: what the voice gets (maybe a tag); text: what's shown
            audio = None
            if gen == self._gen:
                if self.engine == "system" or (self.engine in ("kokoro", "mlx") and self.model is not None):
                    try:
                        audio = self._synth(said)
                    except Exception as e:  # pragma: no cover
                        print(f"[tts] synthesis failed: {e}")
                        audio = text  # play loop falls back to `say`
                else:
                    audio = text
            self._audio_q.put((gen, audio, text))

    def _run(self, cmd: list[str]) -> None:
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._proc.wait()
        self._proc = None

    def _done(self) -> None:
        with self._lock:
            self._pending -= 1
            if self._pending <= 0:
                self._pending = 0
                self._interrupt.clear()
                self._idle.set()
                if self.on_idle:
                    try:
                        self.on_idle()
                    except Exception:
                        pass

    def _play_loop(self) -> None:
        import struct

        while True:
            gen, audio, text = self._audio_q.get()
            if audio is not None and gen == self._gen and not isinstance(audio, str) and self._player is not None:
                x = shape(audio, self.sample_rate, text)
                self._next_id += 1
                cid = self._next_id
                self._chunks[cid] = text
                if self._send(b"P" + struct.pack("<II", cid, len(x)) + x.astype("<f4").tobytes()):
                    continue  # the player reports start and end; the next chunk is sent right away
                self._chunks.pop(cid, None)
            try:
                if audio is None or gen != self._gen:
                    continue
                if self.first_audio_at is None:
                    self.first_audio_at = time.perf_counter()
                if self.on_play:
                    try:
                        self.on_play(text)
                    except Exception:
                        pass
                if isinstance(audio, str):
                    self._run(["say", audio])
                else:
                    path = os.path.join(self._tmpdir, "say.wav")
                    write_wav(path, audio, self.sample_rate)
                    self._run(["afplay", path])
            except Exception as e:  # pragma: no cover
                print(f"[tts] playback failed: {e}")
            finally:
                self._done()


SYSTEM_RATE = 24000


def say_args(text: str, voice: str | None, rate, out: str) -> list[str]:
    """`say` writing 16-bit mono WAV at SYSTEM_RATE; voice like "Evan (Enhanced)", rate in words per minute."""
    cmd = ["say", "-o", out, f"--data-format=LEI16@{SYSTEM_RATE}"]
    if voice:
        cmd += ["-v", str(voice)]
    if rate:
        cmd += ["-r", str(int(rate))]
    return cmd + ["--", text]


def read_wav(path: str) -> np.ndarray:
    with wave.open(path, "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32767
        return x.reshape(-1, w.getnchannels()).mean(axis=1) if w.getnchannels() > 1 else x


def system_synth(text: str, voice: str | None, rate, tmpdir: str) -> np.ndarray:
    fd, path = tempfile.mkstemp(suffix=".wav", dir=tmpdir)
    os.close(fd)
    try:
        subprocess.run(say_args(text, voice, rate, path), check=True, capture_output=True, timeout=60)
        return read_wav(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def voice_installed(voice: str | None, ids: list[str] | None = None) -> bool:
    """Is this macOS voice downloaded? `say` quietly uses the default voice for a missing one, so ask AppKit.
    "Evan (Enhanced)" matches an id with both "evan" and "enhanced" in it; a plain name or an id also works."""
    import re

    if not voice:
        return True
    if ids is None:
        try:
            from AppKit import NSSpeechSynthesizer

            ids = [str(v) for v in NSSpeechSynthesizer.availableVoices()]
        except Exception:  # pragma: no cover - no AppKit: trust the setting
            return True
    m = re.fullmatch(r"\s*(.+?)\s*\((enhanced|premium)\)\s*", str(voice), re.I)
    name, quality = (m.group(1), m.group(2)) if m else (str(voice).strip(), "")
    for vid in ids:
        if vid.lower() == name.lower():
            return True
        parts = vid.lower().split(".")
        if name.lower() in parts and (quality.lower() in parts if quality else True):
            return True
    return False


def _silence_model_prints(model) -> None:
    """Chatterbox prints a line for every sentence; keep the log readable (only that module's print)."""
    import sys

    for name, mod in list(sys.modules.items()):
        if name.startswith("mlx_audio.tts.models.chatterbox") and hasattr(mod, "__dict__"):
            mod.__dict__["print"] = lambda *a, **k: None


def split_clauses(sentence: str, min_words: int = 4) -> list[str]:
    """Split at , ; : when each piece keeps at least min_words words."""
    import re

    pieces = re.split(r"(?<=[,;:])\s+", sentence)
    out: list[str] = []
    for p in pieces:
        if out and (len(out[-1].split()) < min_words or len(p.split()) < min_words):
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    if len(out) > 1 and len(out[-1].split()) < min_words:
        out[-2:] = [f"{out[-2]} {out[-1]}"]
    return out


def shape(audio: np.ndarray, rate: int, text: str = "", thr: float = 0.01) -> np.ndarray:
    """Trim the model's own silence at both ends, then add a short natural pause: a bit longer after a sentence
    than after a comma. 5 ms fades (no clicks), -1 dBFS ceiling."""
    x = np.asarray(audio, dtype=np.float32)
    loud = np.where(np.abs(x) > thr)[0]
    if len(loud):
        x = x[max(0, loud[0] - int(0.03 * rate)): loud[-1] + int(0.06 * rate)]
    x = x.copy()
    n = min(len(x) // 2, int(rate * 0.005))
    if n:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    top = float(np.abs(x).max()) if len(x) else 0.0
    if top > 0.89:
        x *= 0.89 / top
    end = text.rstrip()[-1:] if text.strip() else "."
    pause = 0.22 if end in ".!?…\"'”" else 0.12 if end in ",;:—-" else 0.16
    return np.concatenate([x, np.zeros(int(rate * pause), dtype=np.float32)])


def write_wav(path: str, audio: np.ndarray, rate: int, fade_ms: float = 5.0, peak: float = 0.89) -> None:
    """16-bit mono WAV with short fades (no clicks) and a -1 dBFS ceiling (no clipping)."""
    x = np.asarray(audio, dtype=np.float32).copy()
    n = min(len(x) // 2, int(rate * fade_ms / 1000))
    if n:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    top = float(np.abs(x).max()) if len(x) else 0.0
    if top > peak:
        x *= peak / top
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((x * 32767).astype("<i2").tobytes())
