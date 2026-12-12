#!/usr/bin/env bash
# openride launcher for macOS and Linux: creates a virtualenv on first run, then starts the app.
# Any arguments are passed through, e.g.  ./run.sh --sim
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  echo "openride needs Python 3.10 or newer; $PY is $("$PY" --version 2>&1 || echo missing)."
  echo "Install Python 3.12 from https://www.python.org/downloads/ (macOS: or 'brew install python'),"
  echo "then run again, or point to it: PYTHON=/path/to/python3.12 ./run.sh"
  exit 1
fi
if [ ! -x .venv/bin/openride ]; then
  echo "First run: setting up a Python environment in .venv ..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/pip install -e .
fi
exec .venv/bin/openride serve "$@"
