#!/usr/bin/env bash
# Runs what CI (.github/workflows/test.yml) runs: black --check, then pytest.
# Ends with VERIFY OK when everything passes.
#
#   scripts/verify.sh           run the checks against .venv
#   scripts/verify.sh --setup   create .venv and install requirements-dev.txt first
#
# CI uses Python 3.12. No CI step needs infrastructure: the tests start their own
# mock backends.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

bin=.venv/bin
[ -d .venv/Scripts ] && bin=.venv/Scripts

if [ "${1:-}" = "--setup" ]; then
  if [ ! -d .venv ]; then
    py=python3
    command -v "$py" >/dev/null 2>&1 || py=python
    "$py" -m venv .venv
    bin=.venv/bin
    [ -d .venv/Scripts ] && bin=.venv/Scripts
  fi
  "$bin/python" -m pip install -r requirements-dev.txt
fi

if [ ! -x "$bin/python" ] && [ ! -x "$bin/python.exe" ]; then
  echo "No .venv. Create it with: scripts/verify.sh --setup" >&2
  exit 1
fi

echo "== black --check"
"$bin/python" -m black --check .

echo "== pytest"
"$bin/python" -m pytest tests/ -v

echo "VERIFY OK"
