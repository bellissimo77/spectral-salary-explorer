#!/bin/sh
set -eu
cd "$(dirname "$0")"
RUNTIME="${SPECTRAL_RUNTIME:-$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies}"
BUNDLED="$RUNTIME/python/bin/python3"
ENTRY=server.py
if [ "${1:-}" = replay-checks ]; then
  ENTRY=scripts/replay-checks.py
  shift
elif [ "${1:-}" = replay ]; then
  ENTRY=scripts/replay-month.py
  shift
fi
if [ -x "$BUNDLED" ]; then
  exec "$BUNDLED" "$ENTRY" "$@"
fi
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
if ! .venv/bin/python -c 'import reportlab, openpyxl, xlsxwriter, certifi' 2>/dev/null; then
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python "$ENTRY" "$@"
