#!/usr/bin/env bash
# Paradev workspace setup: a fresh .venv with the Python packages, nothing more.
# Models (Parakeet, Kokoro, Ollama) and the Ollama service are shared per machine,
# so a new worktree does not need to download or start anything: run
# ./scripts/setup.sh once on the Mac if those are missing.
#
# Personal data never enters the worktree. The owner's folder
# (~/Library/Application Support/Samantha, or SAMANTHA_HOME) and the Keychain are
# read by the app at run time, in place; this script copies nothing from them,
# never sets SAMANTHA_HOME, and ends by checking the worktree is clean of them.
set -euo pipefail
cd "${SUPERSET_WORKSPACE_PATH:-$(dirname "$0")/..}"
unset SAMANTHA_HOME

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

echo "==> Privacy: pre-commit hook and a scan of the worktree"
# The pre-commit hook lives in the shared .git (one install covers every worktree).
HOOKS="$(git rev-parse --git-common-dir)/hooks"
if [[ ! -e "$HOOKS/pre-commit" ]]; then
  mkdir -p "$HOOKS"
  ln -s "$(git rev-parse --git-common-dir)/../scripts/check_private.py" "$HOOKS/pre-commit"
  echo "installed $HOOKS/pre-commit"
fi
# None of the owner's files may exist here, tracked or not (they belong in the Samantha folder).
PERSONAL=(profile.yaml agent/memory.md agent/routing.md agent/learned.md agent/rules.md agent/vocabulary.yaml agent/vocabulary.auto.yaml)
for f in "${PERSONAL[@]}"; do
  if [[ -e "$f" ]]; then echo "ERROR: personal file $f found in the worktree; remove it, it belongs in the Samantha folder"; exit 1; fi
done
# (home.example/me/profile.yaml is the template, not the owner's; only the paths above count.)
if [[ -n "$(git ls-files -- "${PERSONAL[@]}")" ]]; then
  echo "ERROR: a personal file is tracked by git: $(git ls-files -- "${PERSONAL[@]}")"; exit 1
fi
# Secrets and the owner's private words in every tracked file (reads the owner's folder, copies nothing).
.venv/bin/python scripts/check_private.py --all

echo "==> Done. Tests: .venv/bin/python -m pytest -q"
