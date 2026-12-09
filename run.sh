#!/usr/bin/env bash
# openride launcher for macOS and Linux: creates a virtualenv on first run, then starts the app.
# Any arguments are passed through, e.g.  ./run.sh --sim
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if [ ! -x .venv/bin/openride ]; then
  echo "First run: setting up a Python environment in .venv ..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/pip install -e .
fi
exec .venv/bin/openride serve "$@"
