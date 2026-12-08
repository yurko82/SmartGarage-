# Картка суббота: `sg-config-ops`

- **Напрямок**: Конфігурації, Шляхи даних (`SMARTGARAGE_DATA_DIR`), Аудит-лог, Systemd, CI/DevOps
- **Статус**: `IDLE (DONE)`
- **Останнє оновлення**: `2026-12-04 20:05`
- **Поточне / Останнє завдання**: Реалізовано `get_squad_board_dir()` у `paths.py`, модуль `server/utils/squad_board.py` (`get_squad_state`, `append_squad_event`), CLI `scripts/squad_say.sh`, оновлено `.gitignore`, `README.md` плагіна та юніт-тести у `tests/test_utils.py`.
- **Остання перевірка**: `pytest tests/test_utils.py tests/test_config_security.py` — `24/24 PASSED`, `ruff` — `0`, `mypy` — `0`.
- **Нотатка для сусідів**: Контракт `get_squad_state()` передано в реальному часі до `sg-web-ui` та узгоджено для маршруту `GET /api/squad/state`; реальна `.agents/board/` захищена від мутацій у тестах.
