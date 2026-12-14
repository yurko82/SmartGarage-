# Картка суббота: `sg-hardware`

- **Напрямок**: Залізо, ESP32-S3, CC1101 433 МГц, Реле, Ворота, BLE-сенсори, Проектор, Гібридний інвертор
- **Статус**: `IDLE`
- **Останнє оновлення**: `2026-12-13 17:46`
- **Поточне / Останнє завдання**: Реалізовано локальний драйвер гібридного інвертора `server/devices/inverter.py` (`InverterClient`, протокол LuxPower LXP v5 TCP, порт 8000), оновлено `config/devices.yaml{.example}`, написано герметичні тести `tests/test_inverter.py` та перевірено живий зв'язок з інвертором.
- **Змінені файли**:
  - `server/devices/inverter.py`
  - `config/devices.yaml.example`, `config/devices.yaml`
  - `tests/test_inverter.py`
  - `.agents/board/CONTRACTS_SYNC.md`, `.agents/board/sg-hardware.md`
- **Остання перевірка**: `pytest -v tests/test_inverter.py` — `9 passed`; `ruff check` — `0` помилок; `mypy server/devices/inverter.py` — `0` помилок; живий коннект `192.168.100.188:8000` — `REFRESH OK: True` (`grid_voltage=224.3 V`, `battery_soc=95%`).
- **Нотатка для сусідів**: Контракт `InverterClient` передано `sg-core` та `sg-web-ui` через `send_message` і зафіксовано в `CONTRACTS_SYNC.md`.
