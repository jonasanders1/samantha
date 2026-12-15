#!/usr/bin/env bash
# Paradev workspace setup: a fresh .venv with the Python packages, nothing more.
# Models (Parakeet, Kokoro, Ollama) and the Ollama service are shared per machine,
# so a new worktree does not need to download or start anything: run
# ./scripts/setup.sh once on the Mac if those are missing.
set -euo pipefail
cd "${SUPERSET_WORKSPACE_PATH:-$(dirname "$0")/..}"

if [[ -d .venv ]]; then
  echo "==> .venv already exists, reusing it"
else
  echo "==> Creating .venv"
  if command -v uv >/dev/null; then
    uv venv --quiet --python 3.12 .venv
  else
    PY=""
    for c in python3.12 python3.11 python3.13 "$(brew --prefix 2>/dev/null)/opt/python@3.12/bin/python3.12"; do
      if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
    done
    [[ -n "$PY" ]] || { echo "Need Python 3.11-3.13 (brew install python@3.12) or uv"; exit 1; }
    "$PY" -m venv .venv
  fi
fi

echo "==> Installing Python packages"
if command -v uv >/dev/null; then
  uv pip install --quiet --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
  uv pip install --quiet --python .venv/bin/python --no-deps silero-vad
  if [[ "${WAKEWORD:-0}" == "1" ]]; then uv pip install --quiet --python .venv/bin/python -r requirements-wakeword.txt; fi
else
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
  .venv/bin/pip install -q --no-deps silero-vad
  if [[ "${WAKEWORD:-0}" == "1" ]]; then .venv/bin/pip install -q -r requirements-wakeword.txt; fi
fi

echo "==> Done. Tests: .venv/bin/python -m pytest -q"
