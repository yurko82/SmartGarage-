#!/usr/bin/env bash
# scripts/smoke.sh — Швидка комплексна перевірка працездатності SmartGarage
set -eo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=================================================="
echo "  SmartGarage Smoke Test & Integrity Check        "
echo "=================================================="

# 1. Визначення Python / Pytest
if [ -n "$VENV_PYTHON" ] && [ -x "$VENV_PYTHON" ]; then
    PY="$VENV_PYTHON"
elif [ -x "$HOME/AI/sg-venv/bin/python" ]; then
    PY="$HOME/AI/sg-venv/bin/python"
elif [ -x "$HOME/AI/OpenInterpreter/venv/bin/python" ]; then
    PY="$HOME/AI/OpenInterpreter/venv/bin/python"
else
    PY="python3"
fi

PYTEST="$(dirname "$PY")/pytest"
if [ ! -x "$PYTEST" ]; then
    PYTEST="pytest"
fi

PIO_BIN="$HOME/.local/bin/pio"
if [ ! -x "$PIO_BIN" ]; then
    PIO_BIN="$(command -v pio || true)"
fi

echo "[1/5] Перевірка компіляції байт-коду Python..."
$PY -m compileall -q server/ tests/ scripts/
echo "  -> Байт-код скомпільовано успішно."

echo "[2/5] Запуск юніт-тестів..."
TESTING=true \
ADMIN_PIN=9876 \
ESP32_API_KEY=ci_test_esp32_key_12345 \
OPENROUTER_API_KEY='' \
PYTHONPATH=. \
$PYTEST -q tests/
echo "  -> Усі тести пройдено успішно."

echo "[3/5] Перевірка відсутності витоку реальних MAC/секретів та дотримання мовної політики..."
$PY - <<'PY'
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
    print("  [ПОМИЛКА] Знайдено недозволені MAC-адреси у коді/конфігах:")
    for v in violations:
        print("   ", v)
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
    echo "  [ПОМИЛКА] Знайдено російськомовний текст поза дозволеними фільтрами!"
    echo "$RU_LEAKS"
    exit 1
fi
echo "  -> Жодних витоків MAC-адрес та порушень мовної політики не виявлено."

echo "[4/5] Перевірка компіляції прошивки ESP32..."
if [ -n "$PIO_BIN" ] && [ -x "$PIO_BIN" ]; then
    if [ ! -f "esp32/src/secrets.h" ] && [ -f "esp32/src/secrets.h.example" ]; then
        cp esp32/src/secrets.h.example esp32/src/secrets.h
    fi
    $PIO_BIN run -d esp32 -s
    echo "  -> Прошивка ESP32 зібрана успішно."
else
    echo "  [ПРОПУЩЕНО] PlatformIO не встановлено або не знайдено в PATH."
fi

echo "[5/5] Перевірка стану локальних сервісів..."
if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet mosquitto; then
        echo "  -> Mosquitto MQTT: active"
    else
        echo "  -> Mosquitto MQTT: inactive (або не налаштовано як системний сервіс)"
    fi
    if systemctl --user is-active --quiet smartgarage 2>/dev/null; then
        echo "  -> smartgarage (user service): active"
    elif systemctl is-active --quiet smartgarage 2>/dev/null; then
        echo "  -> smartgarage (system service): active"
    else
        echo "  -> smartgarage: inactive (запущено вручну або зупинено)"
    fi
fi

echo "=================================================="
echo "  Всі smoke-перевірки пройдено успішно (ЗЕЛЕНИЙ СТАН) "
echo "=================================================="