#!/usr/bin/env bash
# scripts/smoke.sh — Комплексна перевірка працездатності та цілісності SmartGarage
set -eo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

SMOKE_MODE="${SMOKE_MODE:-full}"
for arg in "$@"; do
    case "$arg" in
        --ci)
            SMOKE_MODE="ci"
            ;;
        --full)
            SMOKE_MODE="full"
            ;;
        *)
            echo "[FAIL] Невідомий аргумент: $arg (підтримуються: --ci, --full)" >&2
            exit 2
            ;;
    esac
done

FAILED_COUNT=0
SKIPPED_OPTIONAL_COUNT=0

echo "=================================================="
echo "  SmartGarage Smoke Test & Integrity Check        "
echo "  Режим: $SMOKE_MODE"
echo "=================================================="

# 1. Визначення Python / Pytest
if [ -n "${VENV_PYTHON:-}" ] && [ -x "$VENV_PYTHON" ]; then
    PY="$VENV_PYTHON"
elif [ -x "$HOME/AI/sg-venv/bin/python" ]; then
    PY="$HOME/AI/sg-venv/bin/python"
elif [ -x "$REPO_ROOT/venv/bin/python" ]; then
    PY="$REPO_ROOT/venv/bin/python"
elif [ -x "$HOME/AI/OpenInterpreter/venv/bin/python" ]; then
    PY="$HOME/AI/OpenInterpreter/venv/bin/python"
else
    PY="python3"
fi

PYTEST="$(dirname "$PY")/pytest"
if [ ! -x "$PYTEST" ]; then
    PYTEST="pytest"
fi

if [ -z "${PIO_BIN+x}" ]; then
    PIO_BIN="$HOME/.local/bin/pio"
    if [ ! -x "$PIO_BIN" ]; then
        PIO_BIN="$(command -v pio || true)"
    fi
fi

SYSTEMCTL_BIN="${SYSTEMCTL_BIN:-systemctl}"

echo "[1/6] Перевірка компіляції байт-коду Python..."
"$PY" -m compileall -q server/ tests/ scripts/
echo "  -> Байт-код скомпільовано успішно."

echo "[2/6] Валідація JSON-конфігів..."
"$PY" - <<'PY'
import json
import pathlib
import sys

json_files = [
    pathlib.Path("config/rf_mappings.json"),
    pathlib.Path("config/automation_rules.json"),
    pathlib.Path(".agents/plugins/smartgarage-squad/plugin.json"),
]
for path in json_files:
    if not path.is_file():
        print(f"  [FAIL] Відсутній обов'язковий JSON-файл: {path}", file=sys.stderr)
        sys.exit(1)
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"  [FAIL] Невалідний JSON у {path}: {exc}", file=sys.stderr)
        sys.exit(1)
print(f"  -> Перевірено JSON-файлів: {len(json_files)} (OK).")
PY

echo "[3/6] Запуск юніт-тестів..."
if [ "${SMOKE_FAST_TESTS:-0}" = "1" ]; then
    echo "  -> [FAST] Пропущено повний прогін pytest (SMOKE_FAST_TESTS=1)."
else
    TESTING=true \
    ADMIN_PIN=9876 \
    ESP32_API_KEY=ci_test_esp32_key_12345 \
    OPENROUTER_API_KEY='' \
    PYTHONPATH=. \
    "$PYTEST" -q tests/
    echo "  -> Усі тести пройдено успішно."
fi

echo "[4/6] Перевірка відсутності витоку реальних MAC/секретів та дотримання мовної політики..."
"$PY" - <<'PY'
import re
import subprocess
import sys

mac_re = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
allowed_mac_re = re.compile(
    r"^(?:00:11:22:33:44:[0-9a-f]{2}|aa:bb:cc:[0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2}|ff:ff:ff:ff:ff:ff)$",
    re.IGNORECASE,
)
proc = subprocess.run(
    [
        "git", "grep", "-n", "-I", "-E", r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}",
        "--", "server/", "config/", "esp32/", "scripts/", "devices/", "memory/", "prompts/", ".agents/", ".github/",
    ],
    capture_output=True,
    text=True,
)
violations = []
for line in proc.stdout.splitlines():
    for mac in mac_re.findall(line):
        if not allowed_mac_re.fullmatch(mac):
            violations.append(f"{line} -> {mac}")
if violations:
    print("  [FAIL] Знайдено недозволені MAC-адреси у коді/конфігах:", file=sys.stderr)
    for v in violations:
        print("   ", v, file=sys.stderr)
    sys.exit(1)
PY

RU_LEAKS=$(git grep -n -I -E '[ёъыэЁЪЫЭ]' -- \
    ':!*.pdf' \
    ':!.agents/*' \
    ':!.github/workflows/*' \
    ':!scripts/smoke.sh' \
    ':!training/*' \
    ':!server/router/router.py' \
    ':!server/commands/processor.py' \
    ':!server/ai/tools.py' \
    ':!server/devices/bluetooth_speaker.py' \
    ':!server/services/ytmusic_service.py' \
    ':!server/services/radio_service.py' \
    ':!tests/test_dual_speaker_and_filters.py' \
    ':!tests/test_voice_subsystem.py' || true)
if [ -n "$RU_LEAKS" ]; then
    echo "  [FAIL] Знайдено російськомовний текст поза дозволеними фільтрами!" >&2
    echo "$RU_LEAKS" >&2
    exit 1
fi
echo "  -> Жодних витоків MAC-адрес та порушень мовної політики не виявлено."

echo "[5/6] Перевірка компіляції прошивки ESP32..."
if [ -n "${PIO_BIN:-}" ] && [ -x "$PIO_BIN" ]; then
    if [ ! -f "esp32/src/secrets.h" ] && [ -f "esp32/src/secrets.h.example" ]; then
        cp esp32/src/secrets.h.example esp32/src/secrets.h
    fi
    "$PIO_BIN" run -d esp32 -s
    echo "  -> Прошивка ESP32 зібрана успішно."
else
    echo "  [SKIP/OPTIONAL] PlatformIO не встановлено або не знайдено в PATH."
    SKIPPED_OPTIONAL_COUNT=$((SKIPPED_OPTIONAL_COUNT + 1))
fi

echo "[6/6] Перевірка стану локальних сервісів..."
if [ "$SMOKE_MODE" = "ci" ]; then
    echo "  [SKIP/OPTIONAL] Перевірка сервісів mosquitto/smartgarage пропущена у CI-режимі."
    SKIPPED_OPTIONAL_COUNT=$((SKIPPED_OPTIONAL_COUNT + 1))
else
    SYSTEMCTL_AVAILABLE=0
    if [[ "$SYSTEMCTL_BIN" == */* ]]; then
        [ -x "$SYSTEMCTL_BIN" ] && SYSTEMCTL_AVAILABLE=1
    elif command -v "$SYSTEMCTL_BIN" >/dev/null 2>&1; then
        SYSTEMCTL_AVAILABLE=1
    fi

    if [ "$SYSTEMCTL_AVAILABLE" -eq 0 ]; then
        echo "  [FAIL] Утиліта systemctl недоступна ($SYSTEMCTL_BIN) у бойовому режимі." >&2
        FAILED_COUNT=$((FAILED_COUNT + 1))
    else
        if "$SYSTEMCTL_BIN" is-active --quiet mosquitto; then
            echo "  -> Mosquitto MQTT: active"
        else
            echo "  [FAIL] Сервіс mosquitto не активний." >&2
            FAILED_COUNT=$((FAILED_COUNT + 1))
        fi

        if "$SYSTEMCTL_BIN" --user is-active --quiet smartgarage 2>/dev/null; then
            echo "  -> smartgarage (user service): active"
        elif "$SYSTEMCTL_BIN" is-active --quiet smartgarage 2>/dev/null; then
            echo "  -> smartgarage (system service): active"
        else
            echo "  [FAIL] Сервіс smartgarage не активний." >&2
            FAILED_COUNT=$((FAILED_COUNT + 1))
        fi
    fi
fi

echo "=================================================="
if [ "$FAILED_COUNT" -gt 0 ]; then
    echo "  [FAIL] Smoke-перевірки провалено (помилок: $FAILED_COUNT)"
    echo "=================================================="
    exit 1
elif [ "$SKIPPED_OPTIONAL_COUNT" -eq 0 ]; then
    echo "  Всі smoke-перевірки пройдено успішно (ЗЕЛЕНИЙ СТАН)"
    echo "=================================================="
else
    echo "  Критичні перевірки пройдено (пропущено опційних компонентів: $SKIPPED_OPTIONAL_COUNT — SKIP/OPTIONAL)"
    echo "=================================================="
fi
