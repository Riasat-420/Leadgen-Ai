#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

PYTHON_BIN=""
for candidate in python3.13 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "Python 3.11 or newer is required. Install it, then run ./install.sh again." >&2
  exit 1
fi

"$PYTHON_BIN" -m venv .venv
".venv/bin/python" -m pip install --upgrade pip
".venv/bin/python" -m pip install -r requirements.txt
".venv/bin/python" -m playwright install chromium
[ -f .env ] || cp .env.example .env
mkdir -p outputs
echo "Installation complete. Run .venv/bin/python run.py and open http://localhost:8005"
