"""Train the "hey samantha" openWakeWord model: a small classifier on openWakeWord's speech embeddings.

Data (wakeword-data/, not in git):
  clips/pos/*.wav       synthetic "hey samantha" (macOS say, Kokoro, Chatterbox), 16 kHz
  clips/neg/*.wav       synthetic confusables ("hey sam", "samsung", "hey siri", ...)
  acav_part.npy         part of openWakeWord's precomputed negative features (general audio, speech, music)
  validation_set_features.npy   ~11 h of other audio, only used to count false triggers

usage: train.py [--out samantha/models/hey_samantha.npz]
Prints a JSON line with the held-out hit rate and false triggers per hour.
"""
from __future__ import annotations

import argparse
import json
import random
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "wakeword-data"
CLIPS = Path(__import__("os").environ.get("WAKE_CLIPS") or DATA / "clips")  # WAKE_CLIPS=wakeword-data/orbit/clips
SR = 16000
WIN = 32000           # 2.0 s of audio per training example
FRAMES = 16           # embeddings the model looks at (~1.3 s)
HOLDOUT_VOICES = ("Moira", "Rishi", "Tessa", "Nora", "Grandpa", "af_nova", "am_liam", "bf_lily", "bm_fable", "ff_siwis",
                  "cb_Daniel")


def read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        assert w.getframerate() == SR
    return a


def trim(a: np.ndarray, thr: float = 0.02) -> np.ndarray:
    idx = np.where(np.abs(a) > thr * max(1e-6, np.abs(a).max()))[0]
    return a[idx[0]: idx[-1] + 1] if len(idx) else a


def pink(n: int, rng) -> np.ndarray:
    w = rng.standard_normal(n)
    f = np.fft.rfft(w)
    f /= np.sqrt(np.maximum(1, np.arange(len(f))))
    p = np.fft.irfft(f, n)
    return p / (np.abs(p).max() + 1e-9)


def reverb(a: np.ndarray, rng) -> np.ndarray:
    t60 = rng.uniform(0.15, 0.7)
    n = int(t60 * SR)
    rir = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    rir[0] = 1.0
    from scipy.signal import fftconvolve
    y = fftconvolve(a, rir)[: len(a)]
    return y / (np.abs(y).max() + 1e-9) * np.abs(a).max()


def speed(a: np.ndarray, factor: float) -> np.ndarray:
    from scipy.signal import resample
    return resample(a, max(1, int(len(a) / factor))).astype(np.float32)


class Augmenter:
    def __init__(self, babble: list[np.ndarray], seed: int = 0):
        self.rng = np.random.default_rng(seed)
        self.babble = babble

    def background(self) -> np.ndarray:
        r = self.rng
        kind = r.integers(0, 4)
        if kind == 0:
            bg = r.standard_normal(WIN)
        elif kind == 1:
            bg = pink(WIN, r)
        elif kind == 2 and self.babble:  # other speech underneath
            bg = np.zeros(WIN)
            for _ in range(r.integers(1, 4)):
                b = self.babble[r.integers(len(self.babble))]
                s = r.integers(0, WIN)
                seg = b[: WIN - s]
                bg[s: s + len(seg)] += seg
        else:  # hum / tones, like music or a fan
            t = np.arange(WIN) / SR
            bg = sum(np.sin(2 * np.pi * r.uniform(50, 2000) * t + r.uniform(0, 6)) for _ in range(r.integers(1, 6)))
            bg = bg + 0.3 * pink(WIN, r)
        return bg / (np.sqrt(np.mean(bg ** 2)) + 1e-9)

    def place(self, clip: np.ndarray, end_from_tail: float | None = None) -> np.ndarray:
        """Clip inside a 2 s window, ending `end_from_tail` seconds before the window's end, with noise."""
        r = self.rng
        c = speed(clip, r.uniform(0.88, 1.12)) if r.random() < 0.6 else clip
        if r.random() < 0.5:
            c = reverb(c, r)
        c = c[-WIN:]
        tail = int((end_from_tail if end_from_tail is not None else r.uniform(0.0, 0.25)) * SR)
        x = np.zeros(WIN)
        end = WIN - tail
        start = max(0, end - len(c))
        x[start:end] = c[len(c) - (end - start):]
        sig_rms = np.sqrt(np.mean(c ** 2)) + 1e-9
        snr = r.uniform(3, 30)
        if r.random() < 0.9:
            x = x + self.background() * sig_rms / (10 ** (snr / 20))
        x = x / (np.abs(x).max() + 1e-9) * r.uniform(0.05, 0.9)
        return x


def embed(features, audio: list[np.ndarray]) -> np.ndarray:
    x = (np.stack(audio) * 32767).astype(np.int16)
    e = features.embed_clips(x, batch_size=64)
    return e[:, -FRAMES:, :].astype(np.float32)


def build(n_aug: int = 6, seed: int = 0):
    from openwakeword.utils import AudioFeatures

    feats = AudioFeatures(inference_framework="onnx")
    pos_files = sorted((CLIPS / "pos").glob("*.wav"))
    neg_files = sorted((CLIPS / "neg").glob("*.wav"))
    held = lambda p: any(f"_{v}" in p.stem or p.stem.startswith(v) for v in HOLDOUT_VOICES)
    pos = [(trim(read(p)), held(p)) for p in pos_files]
    neg = [trim(read(p)) for p in neg_files]
    aug = Augmenter(babble=neg, seed=seed)
    rng = random.Random(seed)

    Xp, Xp_test, Xn = [], [], []
    for clip, is_held in pos:
        if is_held:
            Xp_test.append(aug.place(clip))
            Xp_test.append(aug.place(clip))
            continue
        for _ in range(n_aug):
            Xp.append(aug.place(clip))
    for clip in neg:  # confusables, at the end of the window like a real trigger
        for _ in range(3):
            Xn.append(aug.place(clip))
    for clip, is_held in pos:  # partial phrases: "hey sam..." must not fire
        if is_held:
            continue
        for frac in (0.45, 0.65):
            Xn.append(aug.place(clip[: int(len(clip) * frac)]))
        Xn.append(aug.place(clip, end_from_tail=rng.uniform(0.7, 1.0)))  # said long ago: not now
    for _ in range(len(Xp) // 2):  # pure noise
        Xn.append(aug.background() * aug.rng.uniform(0.001, 0.3))

    t = time.time()
    P = embed(feats, Xp)
    Pt = embed(feats, Xp_test)
    N = embed(feats, Xn)
    print(f"embedded {len(P)} pos, {len(Pt)} held-out pos, {len(N)} hard neg in {time.time() - t:.0f}s", flush=True)
    return P, Pt, N


def acav(n: int, seed: int = 0) -> np.ndarray:
    path = DATA / "acav_part.npy"
    total = (path.stat().st_size - 128) // (FRAMES * 96 * 2)
    mm = np.memmap(path, dtype=np.float16, mode="r", offset=128, shape=(total, FRAMES, 96))
    idx = np.sort(np.random.default_rng(seed).choice(total, size=min(n, total), replace=False))
    return np.asarray(mm[idx], dtype=np.float32)


def train(P, N_hard, N_gen, epochs: int = 12, seed: int = 0, pos_div: float = 8.0, mined=None):
    import torch
    from torch import nn

    torch.manual_seed(seed)
    M = mined if mined is not None else np.zeros((0, FRAMES, 96), dtype=np.float32)
    X = np.concatenate([P, N_hard, N_gen, M])
    y = np.concatenate([np.ones(len(P)), np.zeros(len(N_hard) + len(N_gen) + len(M))]).astype(np.float32)
    w = np.concatenate([np.ones(len(P)), np.full(len(N_hard), 2.0), np.full(len(N_gen), 1.0),
                        np.full(len(M), 4.0)]).astype(np.float32)
    w[y == 1] *= (len(N_hard) + len(N_gen)) / len(P) / pos_div  # positives count, but false triggers cost more
    model = nn.Sequential(nn.Flatten(), nn.Linear(FRAMES * 96, 128), nn.LayerNorm(128), nn.ReLU(), nn.Dropout(0.3),
                          nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 1), nn.Sigmoid())
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-3)
    Xt, yt, wt = torch.from_numpy(X), torch.from_numpy(y), torch.from_numpy(w)
    n = len(X)
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(n)
        tot = 0.0
        for i in range(0, n, 512):
            b = perm[i: i + 512]
            p = model(Xt[b]).squeeze(1).clamp(1e-6, 1 - 1e-6)
            loss = (nn.functional.binary_cross_entropy(p, yt[b], reduction="none") * wt[b]).mean()
            opt.zero_grad(); loss.backward(); opt.step()
            tot += float(loss) * len(b)
        for g in opt.param_groups:
            g["lr"] *= 0.8
        print(f"epoch {ep + 1}: loss {tot / n:.4f}", flush=True)
    model.eval()
    return model


def scores(model, X: np.ndarray) -> np.ndarray:
    import torch
    with torch.no_grad():
        return np.concatenate([model(torch.from_numpy(X[i: i + 4096])).squeeze(1).numpy() for i in range(0, len(X), 4096)])


def val_windows(half: int, step: int = 1) -> np.ndarray:
    v = np.load(DATA / "validation_set_features.npy", mmap_mode="r")
    v = np.asarray(v[: len(v) // 2] if half == 0 else v[len(v) // 2:], dtype=np.float32)
    return np.stack([v[j - FRAMES: j] for j in range(FRAMES, len(v) + 1, step)])


def false_triggers_per_hour(model, threshold: float, refractory: int = 25, half: int | None = 1) -> tuple[float, float]:
    """Counted on the second half of the validation set (the first half may be used for mining)."""
    v = np.load(DATA / "validation_set_features.npy", mmap_mode="r").astype(np.float32)
    if half is not None:
        v = v[len(v) // 2:] if half == 1 else v[: len(v) // 2]
    idx = np.arange(FRAMES, len(v) + 1)
    s = np.concatenate([scores(model, np.stack([v[j - FRAMES: j] for j in idx[i: i + 20000]]))
                        for i in range(0, len(idx), 20000)])
    hours = len(v) * 0.08 / 3600
    count, last = 0, -10**9
    for i in np.where(s >= threshold)[0]:
        if i - last >= refractory:
            count += 1
            last = i
    return count / hours, hours


def export(model, out: Path) -> None:
    """Weights as plain arrays (.npz): samantha/wake.py runs the small network with numpy."""
    out.parent.mkdir(parents=True, exist_ok=True)
    l1, ln, l2, l3 = model[1], model[2], model[5], model[7]
    t = lambda x: x.detach().numpy().astype(np.float32)
    np.savez(out, w1=t(l1.weight), b1=t(l1.bias), g=t(ln.weight), beta=t(ln.bias), w2=t(l2.weight), b2=t(l2.bias),
             w3=t(l3.weight), b3=t(l3.bias), frames=np.array(FRAMES))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "samantha/models/hey_samantha.npz"))
    ap.add_argument("--neg", type=int, default=250000)
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--pos-div", type=float, default=8.0)
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--mine-pool", type=int, default=390000)
    ap.add_argument("--mine-n", type=int, default=20000)
    ap.add_argument("--mine-val", type=int, default=0)
    a = ap.parse_args()
    cache = CLIPS.parent / "embeddings.npz"
    if cache.exists() and cache.stat().st_mtime > max(f.stat().st_mtime for f in CLIPS.rglob("*.wav")):
        z = np.load(cache)
        P, Pt, N = z["P"], z["Pt"], z["N"]
    else:
        P, Pt, N = build()
        np.savez(cache, P=P, Pt=Pt, N=N)
    G = acav(a.neg)
    print(f"general negatives: {len(G)}", flush=True)
    m = train(P, N, G, epochs=a.epochs, pos_div=a.pos_div)
    for r in range(a.rounds - 1):  # hard-negative mining: what still fires in other audio is trained again, heavier
        pool = acav(a.mine_pool, seed=100 + r)
        s_pool = scores(m, pool)
        mined = pool[np.argsort(-s_pool)[: a.mine_n]]
        print(f"round {r + 2}: {int((s_pool >= 0.1).sum())} of {len(pool)} other-audio windows score >= 0.1", flush=True)
        m = train(P, N, G, epochs=a.epochs, pos_div=a.pos_div, mined=mined)
    if a.mine_val:  # the first half of the validation audio: what still fires there is trained again
        V = val_windows(0, step=2)
        sv = scores(m, V)
        top = V[np.argsort(-sv)[: a.mine_val]]
        print(f"validation half 1: {int((sv >= 0.5).sum())} windows >= 0.5; retraining with the top {len(top)}", flush=True)
        pool = acav(a.mine_pool, seed=200)
        mined = np.concatenate([pool[np.argsort(-scores(m, pool))[: a.mine_n]], top])
        m = train(P, N, G, epochs=a.epochs, pos_div=a.pos_div, mined=mined)
    export(m, Path(a.out))
    sp, sn = scores(m, Pt), scores(m, N)
    res = {"held_out_n": len(Pt), "fp_eval": "second half of validation_set_features (never trained on)", "sweep": {}}
    for thr in (0.3, 0.5, 0.7, 0.8, 0.9, 0.95):
        fph, hours = false_triggers_per_hour(m, thr)
        res["sweep"][thr] = {"hit": round(float((sp >= thr).mean()), 3), "confusable_fire": round(float((sn >= thr).mean()), 4),
                             "false_per_hour": round(fph, 2)}
    res["fp_eval_hours"] = round(hours, 1)
    res["out"] = a.out
    print(json.dumps(res))
