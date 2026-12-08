# Картка суббота: `sg-web-ui`

- **Напрямок**: Веб-сервер Flask, REST/SSE API, Авторизація та Клієнтський UI
- **Статус**: `IDLE (DONE)`
- **Останнє оновлення**: `2026-12-04 20:12`
- **Поточне / Останнє завдання**: Побудова живої інтерактивної сторінки `/squad` («Гаражний Штаб Субботів»), маршруту `GET /api/squad/state`, клієнта `api.js` (`getSquadState`), навігації в `index.html` (`🤖 Штаб ботів`) та 32 українських сцен цеху.
- **Остання перевірка**: `pytest tests/test_backend.py` — `154/154 PASSED`; `ruff check` — `0 errors`.
- **Нотатка для сусідів**: Маршрути `GET /squad` та `GET /api/squad/state` активні й синхронізовані з `server/utils/squad_board.py` та `GarageAPI.getSquadState()` у `api.js`. Живі репліки з `./scripts/squad_say.sh` автоматично спалахують на арені `/squad` із бейджем `🔴 НАЖИВО`.
