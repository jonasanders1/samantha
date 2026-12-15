"""Render the 3 test sentences with one TTS model to WAV files (never played). Prints one JSON line of metrics.

usage: render_sample.py <label> <model_repo> [voice] [lang_code]
"""
import json, os, resource, sys, time, wave
import numpy as np

SENTENCES = [
    "Hi Alex, Globex fix is done: all 42 tests pass and the branch is pushed.",
    "Do you want me to send this to Ola on Slack: I'm running ten minutes late?",
    "It's quarter past nine and you have two meetings tomorrow.",
]
OUT = os.path.expanduser("~/samantha/voice-samples")
label, repo = sys.argv[1], sys.argv[2]
voice = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "-" else None
lang = sys.argv[4] if len(sys.argv) > 4 else None

import mlx.core as mx
from mlx_audio.tts.utils import load_model

t0 = time.perf_counter()
model = load_model(repo)
load_s = time.perf_counter() - t0
rate = getattr(model, "sample_rate", 24000)


def gen(text, stream=False):
    kw = {"text": text}
    if voice: kw["voice"] = voice
    if lang: kw["lang_code"] = lang
    if stream: kw["stream"] = True
    try:
        return model.generate(**kw)
    except TypeError:
        kw.pop("stream", None)
        return model.generate(**kw)


def render(text):
    t = time.perf_counter(); first = None; chunks = []
    for r in gen(text):
        a = np.asarray(r.audio, dtype=np.float32).reshape(-1)
        if first is None: first = time.perf_counter() - t
        chunks.append(a)
        rate_r = getattr(r, "sample_rate", None)
    total = time.perf_counter() - t
    audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
    return audio, first, total, (rate_r or rate)

render("Warm up.")  # compile kernels
rows = []
for i, s in enumerate(SENTENCES, 1):
    audio, first, total, sr = render(s)
    path = f"{OUT}/{label}_{i}.wav"
    peak = float(np.abs(audio).max()) or 1.0
    x = audio * min(1.0, 0.89 / peak)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(int(sr)); w.writeframes((x * 32767).astype("<i2").tobytes())
    dur = len(audio) / sr
    rows.append((first, total, dur))
first = float(np.mean([r[0] for r in rows])); rtf = float(sum(r[1] for r in rows) / max(sum(r[2] for r in rows), 1e-6))
print(json.dumps({"label": label, "repo": repo, "voice": voice, "load_s": round(load_s, 1),
                  "first_audio_s": round(first, 2), "rtf": round(rtf, 3),
                  "peak_gpu_gb": round(mx.get_peak_memory() / 1e9, 2),
                  "rss_gb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9, 2)}))
