"""Check that the Mac is ready for Samantha:  python -m samantha.doctor"""

from __future__ import annotations

import importlib
import platform
import shutil
import subprocess
import sys

from . import config as config_mod

OK, WARN, BAD = "\033[32m✓\033[0m", "\033[33m!\033[0m", "\033[31m✗\033[0m"
problems = 0


def report(ok: bool | None, label: str, hint: str = "") -> None:
    global problems
    mark = OK if ok else (WARN if ok is None else BAD)
    problems += ok is False
    print(f" {mark} {label}" + (f"\n     {hint}" if hint and not ok else ""))


def main() -> None:
    cfg = config_mod.load()
    print("Samantha doctor\n")

    report(sys.platform == "darwin", f"macOS ({platform.mac_ver()[0] or sys.platform})", "Samantha needs macOS.")
    report(platform.machine() == "arm64", f"Apple Silicon ({platform.machine()})", "MLX models need an M-series Mac.")
    try:
        mem = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) / 2**30
        report(mem >= 15 or None, f"{mem:.0f} GB RAM", "8 GB works but will swap. Close other apps.")
    except Exception:
        report(None, "RAM unknown")
    report(sys.version_info >= (3, 11), f"Python {platform.python_version()}", "Use Python 3.11 or newer.")

    for mod, pip in [("ollama", "ollama"), ("parakeet_mlx", "parakeet-mlx"), ("mlx_audio", "mlx-audio"),
                     ("onnxruntime", "onnxruntime"), ("sounddevice", "sounddevice"), ("pynput", "pynput"),
                     ("misaki", "misaki[en]")]:
        try:
            importlib.import_module(mod)
            report(True, f"python package {pip}")
        except Exception as e:
            report(False, f"python package {pip}", f"pip install {pip}  ({e.__class__.__name__}: {e})")
    try:
        from .stt import _silero_onnx_path

        _silero_onnx_path()
        report(True, "Silero VAD model")
    except Exception as e:
        report(False, "Silero VAD model", str(e))

    report(shutil.which("ollama") is not None, "ollama installed", "brew install ollama")
    try:
        import ollama

        names = [m.model for m in ollama.Client(host=cfg["llm"]["host"]).list().models]
        report(True, "Ollama server running")
        want = cfg["llm"]["model"]
        report(any(n == want or n.startswith(want + ":") for n in names), f"model {want} pulled",
               f"ollama pull {want}")
    except Exception as e:
        report(False, "Ollama server running", f"Open the Ollama app or run `ollama serve`. ({e})")

    # Microphone: macOS returns silence (not an error) when access is denied.
    try:
        import numpy as np
        import sounddevice as sd

        audio = sd.rec(int(0.5 * 16000), samplerate=16000, channels=1, dtype="float32", device=cfg["stt"]["input_device"])
        sd.wait()
        level = float(np.abs(audio).max())
        report(level > 1e-5 or None, f"microphone ({sd.query_devices(kind='input')['name']})",
               "Got pure silence. Allow Microphone for your terminal in System Settings > Privacy & Security.")
    except Exception as e:
        report(False, "microphone", str(e))

    if sys.platform == "darwin":
        r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get dark mode of appearance preferences'],
                           capture_output=True, text=True, timeout=15)
        report(r.returncode == 0, "Automation permission (System Events)",
               "Allow it in System Settings > Privacy & Security > Automation, then re-run. " + r.stderr.strip())

    print("\nAll good." if not problems else f"\n{problems} problem(s) to fix.")


if __name__ == "__main__":
    main()
