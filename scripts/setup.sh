#!/usr/bin/env bash
# One-time setup for Samantha on an Apple Silicon Mac.
# Installs Homebrew packages, a Python venv, the Python packages, and downloads
# all four models (about 4 GB). Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

say_step() { printf "\n\033[1m==> %s\033[0m\n" "$1"; }

[[ "$(uname -s)" == "Darwin" ]] || { echo "Samantha needs macOS."; exit 1; }
[[ "$(uname -m)" == "arm64" ]] || { echo "Samantha needs an Apple Silicon (M-series) Mac."; exit 1; }
command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }

say_step "Homebrew packages (ollama, ffmpeg, portaudio)"
brew install ollama ffmpeg portaudio

say_step "Python 3.11+"
PY=""
for c in python3.12 "$(brew --prefix)/opt/python@3.12/bin/python3.12" python3.11 python3.13; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 13))'; then PY="$c"; break; fi
done
if [[ -z "$PY" ]]; then brew install python@3.12; PY="$(brew --prefix)/opt/python@3.12/bin/python3.12"; fi
echo "Using $PY ($("$PY" --version))"

say_step "Virtual environment in .venv"
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
.venv/bin/pip install -q --no-deps silero-vad
if [[ "${WAKEWORD:-0}" == "1" ]]; then .venv/bin/pip install -q -r requirements-wakeword.txt; fi

say_step "Ollama server"
if ! curl -s localhost:11434/api/version >/dev/null; then
  brew services start ollama
  for _ in $(seq 1 20); do curl -s localhost:11434/api/version >/dev/null && break; sleep 1; done
fi
MODEL="$(.venv/bin/python -c 'from samantha.config import load; print(load()["llm"]["model"])')"
say_step "Language model: $MODEL"
ollama pull "$MODEL"

say_step "Speech models (Parakeet, Kokoro)"
.venv/bin/python - <<'PY'
from samantha.config import load
cfg = load()
from parakeet_mlx import from_pretrained
from_pretrained(cfg["stt"]["model"]); print("Parakeet ready")
from mlx_audio.tts.utils import load_model
m = load_model(cfg["tts"]["model"])
list(m.generate(text="Hello.", voice=cfg["tts"]["voice"], lang_code=cfg["tts"]["lang_code"])); print("Kokoro ready")
PY

say_step "Checking everything"
.venv/bin/python -m samantha.doctor || true

cat <<'MSG'

Setup done. Next:
  source .venv/bin/activate
  python -m samantha --text --dry-run     # step 2: type commands, nothing runs
  python -m samantha.eval                 # tool accuracy on 32 test commands
  python -m samantha --text               # type commands, actions run
  python -m samantha --trigger enter      # voice: press Enter, then speak
  python -m samantha                      # voice: tap right Option, then speak
MSG
