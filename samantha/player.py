"""One continuous audio output for Samantha's voice, in its own process.

The Speaker sends chunks of speech; they play back to back on one open stream, so there's no gap from starting a
player per sentence (afplay needed ~0.8 s per sentence) and no click from reopening the device. Running in its own
process keeps the audio callback away from the speech models and the echo canceller in Samantha's process.

Protocol on stdin:  b"P" + id (u32) + n (u32) + n float32 samples   play a chunk
                    b"C"                                              clear: drop everything (fades out in 10 ms)
On stdout: "start <id>" when a chunk begins to sound, "end <id>" when it has finished (or was dropped).
"""

from __future__ import annotations

import collections
import struct
import sys
import threading

import numpy as np


def main(rate: int) -> None:
    import sounddevice as sd

    lock = threading.Lock()
    chunks: collections.deque = collections.deque()   # [id, samples, position]
    events: list[str] = []
    wake = threading.Event()

    def say(line: str) -> None:
        events.append(line)
        wake.set()

    def callback(out, frames, t, status):
        buf = out[:, 0]
        buf.fill(0.0)
        i = 0
        with lock:
            while i < frames and chunks:
                c = chunks[0]
                if c[2] == 0:
                    say(f"start {c[0]}")
                take = min(frames - i, len(c[1]) - c[2])
                buf[i:i + take] = c[1][c[2]:c[2] + take]
                c[2] += take
                i += take
                if c[2] >= len(c[1]):
                    chunks.popleft()
                    say(f"end {c[0]}")

    def writer() -> None:
        while True:
            wake.wait()
            wake.clear()
            while events:
                sys.stdout.write(events.pop(0) + "\n")
            sys.stdout.flush()

    threading.Thread(target=writer, daemon=True).start()
    stdin = sys.stdin.buffer
    with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", blocksize=480, latency="low",
                         prime_output_buffers_using_stream_callback=False,
                         callback=callback):
        sys.stdout.write("ready\n")
        sys.stdout.flush()
        while True:
            op = stdin.read(1)
            if not op:
                return
            if op == b"P":
                cid, n = struct.unpack("<II", stdin.read(8))
                data = stdin.read(n * 4)
                x = np.frombuffer(data, dtype=np.float32).copy()
                with lock:
                    chunks.append([cid, x, 0])
            elif op == b"C":
                with lock:
                    keep = chunks[0] if chunks and chunks[0][2] > 0 else None
                    dropped = [c[0] for c in chunks if c is not keep]
                    chunks.clear()
                    if keep is not None:  # the sound playing now fades out over 10 ms instead of a click
                        n, pos = int(rate * 0.01), keep[2]
                        tail = keep[1][pos:pos + n]
                        keep[1] = np.concatenate([keep[1][:pos], tail * np.linspace(1, 0, len(tail), dtype=np.float32)])
                        chunks.append(keep)
                for cid in dropped:
                    say(f"end {cid}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 24000)
