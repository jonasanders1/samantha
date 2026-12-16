"""Measure the "hey orbit" detector from files only (nothing is played, the mic is not used).

usage: measure.py [--model orbit/models/hey_orbit.npz] [--cpu-seconds 300] [--threshold 0.5]
Prints one JSON line: CPU % of one core and memory added while idle, false triggers per hour on long
speech files, and the hit rate on held-out "hey orbit" clips run through the real streaming detector.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DATA = ROOT / "wakeword-data"
from scripts.wakeword.train import CLIPS, HOLDOUT_VOICES  # noqa: E402

CHUNK = 1280


def rss_mb() -> float:
    import subprocess
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True).stdout
    return int(out.strip()) / 1024


def read(p: Path) -> np.ndarray:
    with wave.open(str(p)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def stream_scores(model, audio: np.ndarray) -> np.ndarray:
    model.reset()
    return np.array([model.feed(audio[i:i + CHUNK]) for i in range(0, len(audio) - CHUNK + 1, CHUNK)])


def trigger_at(s: np.ndarray, thr: float, refractory: int = 25) -> list[int]:
    out, last = [], -10**9
    for i in np.where(s >= thr)[0]:
        if i - last >= refractory:
            out.append(int(i)); last = i
    return out


def triggers(s: np.ndarray, thr: float, refractory: int = 25) -> int:
    return len(trigger_at(s, thr, refractory))


CHECK = None
NAMES = (__import__("os").environ.get("WAKE_NAMES") or "orbit,orbits,orbitz,orbids,orbut,orbet").split(",")  # as in config.yaml trigger.names
TAIL = 4  # chunks after the trigger before the check (VoiceWake.tail_chunks)


def check(audio: np.ndarray, end_chunk: int) -> tuple[bool, str]:
    """Stage 2 as in Orbit: Parakeet on the 2 s up to the trigger, its name must be in it."""
    from orbit.wake import heard_name
    end = (end_chunk + 1 + TAIL) * CHUNK  # Orbit waits 0.3 s more, then checks the last 2.5 s
    text = CHECK(audio[max(0, end - 40000): end])
    return heard_name(text, NAMES), text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "orbit/models/hey_orbit.npz"))
    ap.add_argument("--cpu-seconds", type=float, default=300)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--tail", type=int, default=4)
    ap.add_argument("--check", action="store_true", help="also run stage 2 (Parakeet) on each trigger")
    a = ap.parse_args()
    global TAIL
    TAIL = a.tail
    import numpy  # noqa: F401  (count numpy itself as already there, like in Orbit)
    import sounddevice  # noqa: F401
    from orbit.stt import SileroVAD  # Orbit already runs onnxruntime for the VAD: count only what's new
    SileroVAD()
    base = rss_mb()
    from orbit.wake import WakeModel
    model = WakeModel(a.model)
    model.feed(np.zeros(CHUNK * 20, dtype=np.float32))
    added = rss_mb() - base
    out: dict = {"rss_added_mb": round(added, 1)}
    if a.check:
        global CHECK
        from parakeet_mlx import from_pretrained
        from orbit.config import load
        from orbit.stt import Listener
        lst = Listener(load()["stt"])
        lst.load()
        CHECK = lst.transcribe

    # CPU at real-time pace, as the mic would deliver it: a quiet room, then nonstop talk (a podcast).
    rng = np.random.default_rng(0)
    speech = read(DATA / "eval/en_Daniel.wav")
    for phase, src in (("quiet_room", None), ("nonstop_speech", speech)):
        model.reset()
        t_end = time.time() + a.cpu_seconds / 2
        c0 = time.process_time(); w0 = time.time(); i = k = 0
        while time.time() < t_end:
            if src is None:
                frame = rng.standard_normal(CHUNK).astype(np.float32) * 0.003
            else:
                frame = src[i:i + CHUNK]
                i = (i + CHUNK) % (len(src) - CHUNK)
            model.feed(frame)
            k += 1
            time.sleep(max(0.0, w0 + k * 0.08 - time.time()))
        out[f"cpu_pct_one_core_{phase}"] = round(100 * (time.process_time() - c0) / (time.time() - w0), 2)
    out["cpu_measured_s"] = a.cpu_seconds

    # False triggers on long speech files (podcast-like English with confusables, Norwegian).
    fp = {}
    for f in sorted((DATA / "eval").glob("*.wav")):
        x = read(f)
        s = stream_scores(model, x)
        at = trigger_at(s, a.threshold)
        fp[f.stem] = {"minutes": round(len(x) / 16000 / 60, 1), "triggers": len(at),
                      "max_score": round(float(s.max()), 3)}
        if CHECK:
            res = [check(x, i) for i in at]
            fp[f.stem]["after_check"] = sum(ok for ok, _ in res)
            fp[f.stem]["heard"] = sorted({t for _, t in res})[:8]
    mins = sum(v["minutes"] for v in fp.values())
    out["speech_files"] = fp
    out["speech_false_triggers_per_hour"] = round(sum(v["triggers"] for v in fp.values()) / (mins / 60), 2)
    if CHECK:
        out["speech_false_wakes_per_hour_after_check"] = round(sum(v["after_check"] for v in fp.values()) / (mins / 60), 2)

    # Hit rate: held-out voices, clean clip with 1 s silence before and after, through the streaming model.
    hits, n, checked = 0, 0, 0
    for f in sorted((CLIPS / "pos").glob("*.wav")):
        if not any(f"_{v}" in f.stem or f.stem.startswith(v) for v in HOLDOUT_VOICES):
            continue
        x = np.concatenate([np.zeros(16000), read(f) * 0.5, np.zeros(16000)]).astype(np.float32)
        x = x + rng.standard_normal(len(x)).astype(np.float32) * 0.003
        at = trigger_at(stream_scores(model, x), a.threshold)
        hits += bool(at)
        if CHECK and at:
            checked += check(x, at[0])[0]
        n += 1
    out["held_out_hit_rate_stream"] = round(hits / max(1, n), 3)
    out["held_out_clips"] = n
    if CHECK:
        out["held_out_hit_rate_after_check"] = round(checked / max(1, n), 3)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
