#!/usr/bin/env bash
# Оперативне табло постійної бригади субботів SmartGarage
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD_DIR="${ROOT_DIR}/.agents/board"
SYNC_FILE="${BOARD_DIR}/CONTRACTS_SYNC.md"

echo "========================================================================"
echo " 🔧 SMARTGARAGE SQUAD — ТАБЛО ПОСТІЙНИХ СУББОТІВ (Головний Координатор)"
echo "========================================================================"

BOTS=(
  "sg-core"
  "sg-hardware"
  "sg-voice-audio"
  "sg-web-ui"
  "sg-config-ops"
  "sg-qa-auditor"
)

for bot in "${BOTS[@]}"; do
  card="${BOARD_DIR}/${bot}.md"
  if [[ -f "${card}" ]]; then
    status="$(grep -m1 '^\- \*\*Статус\*\*:' "${card}" | sed 's/.*: //' || echo 'UNKNOWN')"
    updated="$(grep -m1 '^\- \*\*Останнє оновлення\*\*:' "${card}" | sed 's/.*: //' || echo '-')"
    domain="$(grep -m1 '^\- \*\*Напрямок\*\*:' "${card}" | sed 's/.*: //' || echo '-')"
    check="$(grep -m1 '^\- \*\*Остання перевірка\*\*:' "${card}" | sed 's/.*: //' || echo '-')"
    printf "\n🤖 %-16s | Статус: %-14s | Оновлено: %s\n" "${bot}" "${status}" "${updated}"
    printf "   Напрямок : %s\n" "${domain}"
    printf "   Перевірка: %s\n" "${check}"
  else
    printf "\n🤖 %-16s | [Картка відсутня: %s]\n" "${bot}" "${card}"
  fi
done

echo ""
echo "------------------------------------------------------------------------"
echo " 📡 ОСТАННІ МІЖБОТНІ ПЕРЕДАЧІ КОНТРАКТІВ (.agents/board/CONTRACTS_SYNC.md)"
echo "------------------------------------------------------------------------"
if [[ -f "${SYNC_FILE}" ]]; then
  grep '^### \[' "${SYNC_FILE}" | tail -n 6
else
  echo "Журнал синхронізації порожній."
fi
echo "========================================================================"
