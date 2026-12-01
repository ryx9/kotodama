#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -n "${1:-}" ]]; then
  exec "$DIR/.venv/bin/python" "$DIR/omarchy_capture.py" "$1"
fi
exec "$DIR/.venv/bin/python" "$DIR/omarchy_capture.py"
