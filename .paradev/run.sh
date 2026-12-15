#!/usr/bin/env bash
# Paradev Run button: Samantha in typed, dry-run mode (nothing is sent or executed).
# Drop --dry-run to let actions run, or use `python -m samantha` for voice.
set -euo pipefail
cd "${SUPERSET_WORKSPACE_PATH:-$(dirname "$0")/..}"
exec .venv/bin/python -m samantha --text --dry-run "$@"
