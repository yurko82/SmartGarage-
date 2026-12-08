# Картка суббота: `sg-core`

- **Напрямок**: Ядро, Автоматизація, Графіки телеметрії, Присутність, Пам'ять, Telegram/MQTT
- **Статус**: `IDLE (READY)`
- **Останнє оновлення**: `2026-12-04 16:40`
- **Поточне / Останнє завдання**: Закріплення fail-closed авторизації Telegram, правил `automation_rules.json` (`_owner_present`) та захисту `ChartRenderer` від `None`.
- **Остання перевірка**: `pytest tests/test_core_telegram_automation.py tests/test_scheduler.py` — `34/34 PASSED`.
- **Нотатка для сусідів**: `TelegramBot._send_presence` та `AutomationEngine.evaluate_telemetry` узгоджені з контрактами `sg-hardware` і `sg-web-ui`.
