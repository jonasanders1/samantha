"""Microphone capture that ignores what the Mac itself is playing (videos, music, Samantha's own voice).

`samantha-capture` (scripts/app/samantha_capture.swift, bundled in Samantha.app) records the
microphone and a Core Audio tap of all system output in sync. Here the system channel
is the reference for WebRTC's echo canceller (LiveKit's AudioProcessingModule), so
only sound from the room reaches the VAD, the wake-word model and the speech model.

Apple's own voice processing (VPIO) only cancels audio played by the same process,
so it can't remove a YouTube video playing in Safari; this can.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
CHUNK = 160  # 10 ms, what WebRTC's audio processing works on


def helper_path() -> str | None:
    """samantha-capture inside Samantha.app (keeps the permissions with Samantha), else a local build."""
    root = Path(__file__).resolve().parent.parent
    for p in (Path.home() / "Applications/Samantha.app/Contents/MacOS/samantha-capture",
              root / "scripts/app/build/samantha-capture"):
        if p.exists():
            return str(p)
    return shutil.which("samantha-capture")


class Decimator:
    """Stateful low-pass + integer downsampling (48 kHz -> 16 kHz) without clicks between blocks."""

    def __init__(self, rate: int):
        from scipy.signal import firwin

        self.factor = max(1, round(rate / SAMPLE_RATE))
        if abs(rate / self.factor - SAMPLE_RATE) > 1:
            raise ValueError(f"unsupported capture rate {rate}")
        self.taps = firwin(64 * self.factor + 1, 7600, fs=rate) if self.factor > 1 else None
        self._zi = None
        self._phase = 0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if self.taps is None:
            return x.astype(np.float32)
        from scipy.signal import lfilter

        if self._zi is None:
            self._zi = np.zeros((len(self.taps) - 1,) + x.shape[1:])
        y, self._zi = lfilter(self.taps, 1.0, x, axis=0, zi=self._zi)
        out = y[self._phase :: self.factor]
        self._phase = (self._phase - len(x)) % self.factor
        return out.astype(np.float32)


class EchoCanceller:
    """WebRTC AEC3 + noise suppression on 10 ms frames of 16 kHz mono float32."""

    def __init__(self, delay_ms: int = 0):
        from livekit import rtc

        self.rtc = rtc
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=True, high_pass_filter=True)
        if delay_ms:
            self.apm.set_stream_delay_ms(delay_ms)

    @staticmethod
    def _pcm(x: np.ndarray) -> bytes:
        return (np.clip(x, -1.0, 1.0) * 32767).astype(np.int16).tobytes()

    def process(self, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
        rtc = self.rtc
        self.apm.process_reverse_stream(rtc.AudioFrame(self._pcm(ref), SAMPLE_RATE, 1, CHUNK))
        frame = rtc.AudioFrame(self._pcm(mic), SAMPLE_RATE, 1, CHUNK)
        self.apm.process_stream(frame)
        return np.frombuffer(bytes(frame.data), dtype=np.int16).astype(np.float32) / 32768.0


class LinearEchoCanceller:
    """Partitioned-block frequency-domain NLMS: subtracts the Mac's sound (as it reaches the mic) without any
    nonlinear suppression, so your voice is left untouched."""
    # Measured offline (2026-12-13, files only): with a video or podcast playing, words wrong 18-25% -> 2-3%, and
    # the end of your sentence is found in ~0.55 s instead of never; WebRTC's AEC3 (with its suppressor) also
    # removed the echo but muffled your voice (words wrong 13-29%).

    def __init__(self, block=256, taps=4096, mu=0.8):
        self.B, self.N, self.P, self.mu = block, 2 * block, taps // block, mu
        self.W = np.zeros((self.P, block + 1), complex)
        self.X = np.zeros((self.P, block + 1), complex)
        self.xprev = np.zeros(block); self.pw = np.full(block + 1, 1e-6)
        self.ib = np.zeros(0); self.ir = np.zeros(0); self.ob = np.zeros(0)
    def _block(self, d, x):
        B = self.B
        Xk = np.fft.rfft(np.concatenate([self.xprev, x])); self.xprev = x
        self.X = np.roll(self.X, 1, axis=0); self.X[0] = Xk
        Y = np.sum(self.W * self.X, axis=0)
        y = np.fft.irfft(Y)[B:]
        e = d - y
        E = np.fft.rfft(np.concatenate([np.zeros(B), e]))
        self.pw = 0.9 * self.pw + 0.1 * (np.abs(Xk) ** 2)
        # adapt less while you talk: the part of the error the filter can't explain is probably your voice
        Ye = np.abs(np.fft.rfft(np.concatenate([np.zeros(B), y]))) ** 2
        ratio = np.clip(Ye / (np.abs(E) ** 2 + 1e-9), 0.15, 1)
        g = self.mu * ratio * E / (self.P * self.pw + 1e-6)
        G = np.conj(self.X) * g
        # constrained update (keeps it a proper linear convolution)
        gt = np.fft.irfft(G, axis=1); gt[:, B:] = 0
        self.W += np.fft.rfft(gt, axis=1)
        return e
    def process(self, mic, ref):
        self.ib = np.concatenate([self.ib, mic]); self.ir = np.concatenate([self.ir, ref])
        while len(self.ib) >= self.B:
            self.ob = np.concatenate([self.ob, self._block(self.ib[:self.B], self.ir[:self.B])])
            self.ib, self.ir = self.ib[self.B:], self.ir[self.B:]
        out, self.ob = self.ob[:len(mic)], self.ob[len(mic):]
        return np.pad(out, (len(mic) - len(out), 0)).astype(np.float32)


class EchoCancelledMic:
    """Runs samantha-capture all the time (so the canceller stays adapted) and hands out 16 kHz frames.

    Use like sounddevice: `with mic.stream(callback): ...` delivers float32 frames of `blocksize`.
    """

    def __init__(self, blocksize: int = 512, helper: str | None = None, delay_ms: int = 0,
                 levels_csv: str | None = None, method: str = "webrtc"):
        self.method = method  # linear (keeps your voice intact) | webrtc (AEC3 + suppression)
        self.blocksize = blocksize
        self.helper = helper or helper_path()
        if not self.helper:
            raise RuntimeError("samantha-capture not found. Run scripts/build_app.sh")
        self.delay_ms = delay_ms
        self._sinks: dict[int, list] = {}  # id -> [callback, blocksize, buffer]: recording and "Hey Samantha" at once
        self._lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.mic_level = 0.0   # RMS of the cleaned mic in the last block (dBFS), for diagnostics
        self.sys_level = 0.0   # RMS of what the Mac is playing
        self.raw_level = 0.0   # RMS of the mic before echo cancelling
        self.error: str | None = None
        self._ready = threading.Event()
        self.levels_csv = levels_csv  # once a second: time, mic before/after echo cancelling, Mac output (dBFS)

    def start(self, timeout: float = 5.0) -> None:
        self.proc = subprocess.Popen([self.helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._read, daemon=True, name="samantha-capture").start()
        threading.Thread(target=self._log_errors, daemon=True).start()
        if not self._ready.wait(timeout):
            self.stop()
            raise RuntimeError(self.error or "samantha-capture didn't start")
        if self.error:
            raise RuntimeError(self.error)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def _log_errors(self) -> None:
        for line in self.proc.stderr:
            text = line.decode(errors="replace").strip()
            if "buffers" not in text:
                self.error = text
                print(f"[capture] {text}", flush=True)

    def _read(self) -> None:
        out = self.proc.stdout
        header = out.readline().decode(errors="replace").split()
        if len(header) != 2 or header[0] != "SAMANTHA-CAPTURE":
            self.error = self.error or "samantha-capture failed to start"
            self._ready.set()
            return
        rate = int(header[1])
        dec = Decimator(rate)
        aec = LinearEchoCanceller() if self.method == "linear" else EchoCanceller(self.delay_ms)
        self._ready.set()
        in_block = rate // 100 * 2 * 4  # 10 ms of [mic, sys] float32
        pending = np.zeros((0, 2), dtype=np.float32)
        frame = np.zeros(0, dtype=np.float32)
        acc: list[tuple[float, float, float]] = []
        while True:
            data = out.read(in_block)
            if not data:
                self.error = self.error or "samantha-capture stopped"
                return
            x = np.frombuffer(data[: len(data) // 8 * 8], dtype=np.float32).reshape(-1, 2)
            pending = np.concatenate([pending, dec(x)])
            while len(pending) >= CHUNK:
                chunk, pending = pending[:CHUNK], pending[CHUNK:]
                clean = aec.process(chunk[:, 0], chunk[:, 1])
                self.raw_level = _db(chunk[:, 0])
                self.sys_level = _db(chunk[:, 1])
                self.mic_level = _db(clean)
                acc.append((self.raw_level, self.sys_level, self.mic_level))
                if len(acc) >= 100:
                    self._write_levels(acc)
                    acc = []
                with self._lock:
                    sinks = list(self._sinks.values())
                for s in sinks:
                    s[2] = np.concatenate([s[2], clean])
                    while len(s[2]) >= s[1]:
                        block, s[2] = s[2][: s[1]], s[2][s[1]:]
                        try:
                            s[0](block.reshape(-1, 1), s[1], None, None)
                        except Exception as e:  # a listener's bug must not stop the capture
                            print(f"[capture] listener failed: {e}", flush=True)

    def _write_levels(self, acc) -> None:
        if not self.levels_csv:
            return
        import time

        raw, sys_, clean = (round(float(np.mean([a[i] for a in acc])), 1) for i in range(3))
        try:
            new = not Path(self.levels_csv).exists()
            with open(self.levels_csv, "a") as f:
                if new:
                    f.write("time,mic_db,mac_output_db,cleaned_db\n")
                f.write(f"{time.strftime('%H:%M:%S')},{raw},{sys_},{clean}\n")
        except OSError:
            pass

    def playing(self, db: float = -55.0) -> bool:
        """Is the Mac playing something right now (any app)?"""
        return self.sys_level > db

    def stream(self, callback, blocksize: int | None = None):
        """Like a sounddevice InputStream: a context manager, or start()/stop()/close()."""
        mic = self
        size = int(blocksize or self.blocksize)

        class _Stream:
            def start(self):
                with mic._lock:
                    mic._sinks[id(self)] = [callback, size, np.zeros(0, dtype=np.float32)]

            def stop(self):
                with mic._lock:
                    mic._sinks.pop(id(self), None)

            close = stop

            def __enter__(self):
                self.start()
                return self

            def __exit__(self, *exc):
                self.stop()

        return _Stream()


def _db(x: np.ndarray) -> float:
    return 20 * math.log10(float(np.sqrt(np.mean(np.square(x)))) + 1e-9)


def make_echo_cancelled_mic(blocksize: int, delay_ms: int = 0, levels_csv: str | None = None,
                            method: str = "webrtc") -> EchoCancelledMic | None:
    """Start echo-cancelled capture, or return None (with a printed reason) to fall back to the plain mic."""
    try:
        mic = EchoCancelledMic(blocksize, delay_ms=delay_ms, levels_csv=levels_csv, method=method)
        mic.start()
        return mic
    except Exception as e:
        print(f"[capture] Echo cancelling unavailable ({e}); using the plain microphone.", flush=True)
        return None


