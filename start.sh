#!/bin/sh
# Opens the migration window. Sets itself up the first time.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
if [ ! -f .venv/ready ] || [ requirements.txt -nt .venv/ready ]; then
  .venv/bin/python -m pip install -q -r requirements.txt
  touch .venv/ready
fi
exec .venv/bin/python -m migrator
