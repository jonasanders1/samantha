#!/usr/bin/env bash
# Paradev Run button: Orbit in typed, dry-run mode (nothing is sent or executed).
# Drop --dry-run to let actions run, or use `python -m orbit` for voice.
set -euo pipefail
cd "${SUPERSET_WORKSPACE_PATH:-$(dirname "$0")/..}"
exec .venv/bin/python -m orbit --text --dry-run "$@"
