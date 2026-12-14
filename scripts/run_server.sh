#!/usr/bin/env bash
# scripts/run_server.sh — Єдина точка запуску сервера SmartGarage для systemd --user та ручного старту
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

VENV_PYTHON=""
if [ -n "${SMARTGARAGE_VENV:-}" ] && [ -x "${SMARTGARAGE_VENV}/bin/python" ]; then
    VENV_PYTHON="${SMARTGARAGE_VENV}/bin/python"
elif [ -x "$HOME/AI/sg-venv/bin/python" ]; then
    VENV_PYTHON="$HOME/AI/sg-venv/bin/python"
elif [ -x "$PROJECT_DIR/venv/bin/python" ]; then
    VENV_PYTHON="$PROJECT_DIR/venv/bin/python"
elif [ -x "$HOME/AI/OpenInterpreter/venv/bin/python" ]; then
    VENV_PYTHON="$HOME/AI/OpenInterpreter/venv/bin/python"
else
    VENV_PYTHON="$(command -v python3 || true)"
fi

if [ -z "$VENV_PYTHON" ]; then
    echo "[ПОМИЛКА] Не знайдено виконуваний інтерпретатор Python для запуску SmartGarage." >&2
    exit 1
fi

if [ "${SMARTGARAGE_PRINT_PYTHON:-0}" = "1" ]; then
    echo "$VENV_PYTHON"
    exit 0
fi

cd "$PROJECT_DIR"
export PYTHONPATH="$PROJECT_DIR"
export PYTHONUNBUFFERED=1

exec "$VENV_PYTHON" -m server.webapp
