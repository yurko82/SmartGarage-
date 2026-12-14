# Картка суббота: `sg-core`

- **Напрямок**: Ядро, Автоматизація, Графіки телеметрії, Присутність, Пам'ять, Telegram/MQTT
- **Статус**: `IDLE`
- **Останнє оновлення**: `2026-12-13 17:47`
- **Поточне / Останнє завдання**: Інтегровано `InverterClient` у `server/core/core.py` (`get_inverter_status`, `evaluate_inverter_alerts`, `get_context_snapshot`, `shutdown`) та `server/services/telegram_bot.py` (`/inverter`, кнопка `⚡ Інвертор`, аліаси, рядок у `/status`).
- **Остання перевірка**: `pytest -v tests/test_core_telegram_automation.py` — `31/31 PASSED`; `ruff check` — `0` помилок.
- **Нотатка для сусідів**: `SmartGarage.get_inverter_status(refresh=False)` повертає повний словник стану `InverterClient` із безпечним fallback; `TelegramBot` підтримує `/inverter` та кнопку `⚡ Інвертор`.
