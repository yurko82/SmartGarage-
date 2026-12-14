#!/usr/bin/env bash
# scripts/provision_mosquitto.sh — Безпечна генерація файлу паролів Mosquitto (config/mosquitto/password.txt)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${MOSQUITTO_ENV_FILE:-$REPO_ROOT/.env}"
OUT_FILE="${MOSQUITTO_PASSWD_OUT:-$REPO_ROOT/config/mosquitto/password.txt}"

read_env_var() {
    local key="$1"
    local file="$2"
    [ -f "$file" ] || return 0
    python3 - "$key" "$file" <<'PY'
import sys
key, path = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8") as fh:
    for raw in fh:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == key:
            v = v.strip()
            if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                v = v[1:-1]
            print(v)
            break
PY
}

if [ -z "${MQTT_USER+x}" ] || [ -z "$MQTT_USER" ]; then
    ENV_USER="$(read_env_var "MQTT_USER" "$ENV_FILE")"
    MQTT_USER="${ENV_USER:-smartgarage}"
fi

if [ -z "${MQTT_PASSWORD+x}" ]; then
    MQTT_PASSWORD="$(read_env_var "MQTT_PASSWORD" "$ENV_FILE")"
fi

if [ -z "${MQTT_PASSWORD:-}" ]; then
    echo "[ПОМИЛКА] MQTT_PASSWORD не задано або порожній. Вкажіть надійний пароль у $ENV_FILE або змінній середовища MQTT_PASSWORD." >&2
    exit 1
fi

if [ "${#MQTT_PASSWORD}" -lt 8 ]; then
    echo "[ПОМИЛКА] Пароль MQTT_PASSWORD занадто короткий (${#MQTT_PASSWORD} симв.): потрібно щонайменше 8 символів." >&2
    exit 1
fi

LOWER_PW="$(printf '%s' "$MQTT_PASSWORD" | tr '[:upper:]' '[:lower:]')"
case "$LOWER_PW" in
    your_mqtt_password|changeme|password)
        echo "[ПОМИЛКА] Пароль MQTT_PASSWORD є небезпечним плейсхолдером ('$MQTT_PASSWORD'). Задайте унікальний пароль." >&2
        exit 1
        ;;
esac

mkdir -p "$(dirname "$OUT_FILE")"

if command -v mosquitto_passwd >/dev/null 2>&1; then
    mosquitto_passwd -b -c "$OUT_FILE" "$MQTT_USER" "$MQTT_PASSWORD"
elif command -v docker >/dev/null 2>&1 && [ "${MOSQUITTO_NO_DOCKER:-0}" != "1" ] && docker image inspect eclipse-mosquitto:2.0 >/dev/null 2>&1; then
    OUT_DIR="$(cd "$(dirname "$OUT_FILE")" && pwd)"
    OUT_NAME="$(basename "$OUT_FILE")"
    docker run --rm -v "$OUT_DIR:/mosquitto/out" eclipse-mosquitto:2.0 \
        mosquitto_passwd -b -c "/mosquitto/out/$OUT_NAME" "$MQTT_USER" "$MQTT_PASSWORD"
else
    python3 - "$MQTT_USER" "$MQTT_PASSWORD" "$OUT_FILE" <<'PY'
import base64
import hashlib
import os
import sys

user, pw, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
salt = os.urandom(12)
iterations = 101
dk = hashlib.pbkdf2_hmac("sha512", pw.encode("utf-8"), salt, iterations)
b64_salt = base64.b64encode(salt).decode("ascii")
b64_dk = base64.b64encode(dk).decode("ascii")
with open(out_path, "w", encoding="utf-8") as fh:
    fh.write(f"{user}:$7${iterations}${b64_salt}${b64_dk}\n")
PY
fi

chmod 600 "$OUT_FILE"
echo "[OK] Файл облікових даних Mosquitto успішно створено: $OUT_FILE (користувач: $MQTT_USER, права: 0600)."
