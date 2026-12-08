#!/usr/bin/env bash
# scripts/squad_say.sh — Запис живої репліки суббота у стрічку Гаражного Штабу (/squad)
# Використання: ./scripts/squad_say.sh <from_bot> <to_bot> "<text>" [kind]
set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "Використання: $0 <from_bot> <to_bot> \"<text>\" [kind]" >&2
  exit 1
fi

FROM_BOT="$1"
TO_BOT="$2"
TEXT="$3"
KIND="${4:-debate}"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "${ROOT_DIR}/venv/bin/python" ]]; then
  PYTHON_BIN="${ROOT_DIR}/venv/bin/python"
elif [[ -x "${HOME}/AI/sg-venv/bin/python" ]]; then
  PYTHON_BIN="${HOME}/AI/sg-venv/bin/python"
else
  PYTHON_BIN="python3"
fi

PYTHONPATH="${ROOT_DIR}" "${PYTHON_BIN}" - "$FROM_BOT" "$TO_BOT" "$TEXT" "$KIND" <<'PY'
import json
import sys
from server.utils.squad_board import append_squad_event

event = append_squad_event(
    from_bot=sys.argv[1],
    to_bot=sys.argv[2],
    text=sys.argv[3],
    kind=sys.argv[4],
)
print(json.dumps(event, ensure_ascii=False))
PY
