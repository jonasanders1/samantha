"""Make "hey samantha" training clips (and confusable negatives) as 16 kHz WAV files. Never plays anything.

usage: gen_clips.py say|kokoro|chatterbox  OUTDIR
"""
import os, random, subprocess, sys, wave
from pathlib import Path

import numpy as np

POS = ["Hey Samantha", "Hey, Samantha.", "Hey Samantha!", "hey samantha?", "Hey Samantha,", "Hey Samantha.",
       "Okay Samantha", "Hi Samantha"]
POS_NO = ["Hei Samantha", "Hey Samantha"]  # for the Norwegian voice
NEG = ["Hey Sam", "Hey Santa", "Samsung", "semantic", "Hey Siri", "Hey Jarvis", "Hey Amanda", "Amanda",
       "Samara", "salamander", "Hey man", "Atlanta", "Hey Samuel", "panther", "Hey, some of them", "say mantra",
       "Hey Sabrina", "Samoa", "Hey Siri, what's up", "Samantha's book", "the semantics", "hey summer",
       "Hey Alexa", "OK Google", "Hey Tamara", "Santa Monica", "Sam and Tanya", "hey, so many", "mantra",
       "I saw Samantha yesterday", "Samantha Smith called", "let's ask Samantha later"]
SAY_VOICES = ["Aman", "Daniel", "Eddy (English (UK))", "Eddy (English (US))", "Flo (English (UK))",
              "Flo (English (US))", "Fred", "Grandma (English (UK))", "Grandma (English (US))",
              "Grandpa (English (UK))", "Grandpa (English (US))", "Junior", "Karen", "Kathy", "Moira", "Ralph",
              "Reed (English (UK))", "Reed (English (US))", "Rishi", "Rocko (English (UK))", "Rocko (English (US))",
              "Samantha", "Sandy (English (UK))", "Sandy (English (US))", "Shelley (English (UK))",
              "Shelley (English (US))", "Tara", "Tessa", "Whisper", "Nora"]
KOKORO = ["af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
          "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
          "am_onyx", "am_puck", "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable",
          "bm_george", "bm_lewis", "ef_dora", "em_alex", "ff_siwis", "if_sara", "im_nicola", "pf_dora", "pm_alex"]


def write(path, audio, rate):
    from scipy.signal import resample_poly
    a = np.asarray(audio, dtype=np.float32).reshape(-1)
    if rate != 16000:
        g = np.gcd(int(rate), 16000)
        a = resample_poly(a, 16000 // g, int(rate) // g)
    a = np.clip(a / max(1e-6, np.abs(a).max()) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((a * 32767).astype(np.int16).tobytes())


def do_say(out):
    rng = random.Random(1)
    n = 0
    for v in SAY_VOICES:
        for kind, phrases in (("pos", POS_NO if v == "Nora" else POS), ("neg", NEG)):
            picks = phrases if kind == "pos" else rng.sample(NEG, 12)
            for p in picks:
                for rate in ([140, 175, 210, 250] if kind == "pos" else [rng.choice([160, 190, 220])]):
                    f = out / kind / f"say_{v.split()[0]}_{abs(hash((v, p, rate))) % 10**8}.wav"
                    if f.exists():
                        continue
                    f.parent.mkdir(parents=True, exist_ok=True)
                    r = subprocess.run(["say", "-v", v, "-r", str(rate), "-o", str(f), "--data-format=LEI16@16000", p],
                                       capture_output=True)
                    n += r.returncode == 0
    print("say clips:", n)


def do_kokoro(out):
    from mlx_audio.tts.utils import load_model
    model = load_model("mlx-community/Kokoro-82M-bf16")
    rng = random.Random(2)
    n = 0
    for v in KOKORO:
        for kind, phrases in (("pos", POS), ("neg", rng.sample(NEG, 8))):
            for p in phrases:
                for speed in ([0.8, 1.0, 1.25] if kind == "pos" else [rng.choice([0.9, 1.1])]):
                    f = out / kind / f"kok_{v}_{abs(hash((v, p, speed))) % 10**8}.wav"
                    if f.exists():
                        continue
                    f.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        chunks = [np.array(r.audio) for r in model.generate(text=p, voice=v, speed=speed, lang_code="a" if v[0] in "a" else ("b" if v[0] == "b" else "a"))]
                        write(f, np.concatenate(chunks), getattr(model, "sample_rate", 24000)); n += 1
                    except Exception as e:
                        print("kokoro", v, p, e)
    print("kokoro clips:", n)


def do_chatterbox(out):
    from mlx_audio.tts.utils import load_model
    model = load_model("mlx-community/chatterbox-turbo-8bit")
    refs = sorted((out / "pos").glob("say_*.wav"))
    rng = random.Random(3)
    refdir = out / "refs"; refdir.mkdir(exist_ok=True)
    # reference voices: 6 s of the macOS voices reading a sentence
    voices = ["Karen", "Daniel", "Moira", "Rishi", "Tessa", "Samantha", "Nora", "Fred", "Flo (English (UK))", "Reed (English (US))"]
    n = 0
    for v in voices:
        ref = refdir / f"{v.split()[0]}.wav"
        if not ref.exists():
            subprocess.run(["say", "-v", v, "-o", str(ref), "--data-format=LEI16@24000",
                            "The weather is nice today, and I think we should go for a long walk by the water."])
        for p in rng.sample(POS, 6):
            for t in (0.6, 0.9):
                f = out / "pos" / f"cb_{v.split()[0]}_{abs(hash((v, p, t))) % 10**8}.wav"
                if f.exists():
                    continue
                try:
                    chunks = [np.array(r.audio) for r in model.generate(text=p, ref_audio=str(ref), temperature=t)]
                    write(f, np.concatenate(chunks), getattr(model, "sample_rate", 24000)); n += 1
                except Exception as e:
                    print("chatterbox", v, p, e); break
    print("chatterbox clips:", n)


if __name__ == "__main__":
    out = Path(sys.argv[2]); (out / "pos").mkdir(parents=True, exist_ok=True); (out / "neg").mkdir(exist_ok=True)
    {"say": do_say, "kokoro": do_kokoro, "chatterbox": do_chatterbox}[sys.argv[1]](out)
