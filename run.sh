#!/usr/bin/env sh
# Start ZeroX on macOS / Linux: creates .venv and installs requirements on first run.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv || exit 1
  .venv/bin/python -m pip install -U pip
  .venv/bin/python -m pip install -r requirements.txt || exit 1
fi
exec .venv/bin/python main.py
