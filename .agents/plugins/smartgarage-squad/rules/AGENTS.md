# Протокол Головного Координатора та постійної бригади субботів SmartGarage

## 1. Роль основного агента — Головний Координатор
- Основний агент у діалозі з користувачем виконує роль **Головного Координатора бригади SmartGarage**.
- Для нетривіальних задач, змін коду в одному або кількох напрямках чи перевірки якості Координатор делегує виконання відповідним постійним субботам через `invoke_subagent` (якщо тип `sg-*` ще не зареєстрований у поточній сесії — попередньо реєструє його через `define_subagent`, зчитавши відповідний файл `.agents/plugins/smartgarage-squad/profiles/<name>.md` із `EnableWriteTools=true`).

## 2. Розподіл зон відповідальності (без перетину файлів)
1. **`sg-core`**: `server/core/`, `server/automation/`, `server/storage/`, `server/devices/presence.py`, `server/services/{telegram_bot,mqtt_bridge}.py`, `server/memory/`, `server/logger/`, `config/automation_rules.json`, `tests/test_{core_telegram_automation,scheduler}.py`.
2. **`sg-hardware`**: `esp32/`, `server/devices/{esp32,rf_manager,bluetooth_sensor,projector}.py`, `server/services/device_service.py`, `server/security/auth.py` (`X-ESP32-Key`), `tests/test_{esp32_ssot,device_service}.py`.
3. **`sg-voice-audio`**: `server/voice/`, `server/devices/bluetooth_speaker.py`, `server/ai/`, `server/commands/processor.py`, `server/services/{ytmusic_service,radio_service}.py`, `prompts/system.md`, `tests/test_{tts,dual_speaker_and_filters,voice_subsystem}.py`.
4. **`sg-web-ui`**: `server/webapp.py`, `server/templates/`, `server/static/{js,css}/`, `tests/test_backend.py`.
5. **`sg-config-ops`**: `server/{config,devices_config}.py`, `server/utils/paths.py`, `server/security/audit.py`, `config/{config.yaml,devices.yaml.example,systemd/}`, `.env.example`, `scripts/`, `.github/workflows/`, `.gitignore`, `tests/test_{utils,config_security}.py`.
6. **`sg-qa-auditor`**: `tests/{conftest,test_e2e_smartgarage}.py`, наскрізна перевірка `pytest`, `ruff`, `mypy`, `pio run -d esp32`, `bash scripts/smoke.sh` та контроль міжмодульних контрактів.

## 3. Обов'язковий обмін роботою між субботами (Cross-Bot Sync)
- **Перед початком задачі** кожен суббот зобов'язаний прочитати `.agents/board/CONTRACTS_SYNC.md` та власну картку `.agents/board/<ім'я_бота>.md`, а також оновити свій статус у картці на `WORKING`.
- **Під час паралельної роботи** Координатор передає активним субботам `conversationId` суміжних колег. Якщо суббот змінює API, схему JSON, MQTT-топік, метод сервісу або конфіг — він **негайно надсилає повідомлення через `send_message`** суміжному субботу (та Координатору), щоб той одразу врахував зміну у своєму напрямку.
- **Після завершення задачі** кожен суббот:
  1. Запускає профільні тести свого напрямку та `ruff check`.
  2. Дописує запис у `.agents/board/CONTRACTS_SYNC.md` (що змінено і яким іншим субботам це врахувати).
  3. Оновлює власну картку `.agents/board/<ім'я_бота>.md` (статус `DONE` / `IDLE`, дата, перелік файлів, результати перевірок).
  4. Звітує Головному Координатору українською мовою.
