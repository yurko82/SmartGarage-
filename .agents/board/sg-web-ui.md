# Картка суббота: `sg-web-ui`

- **Напрямок**: Веб-сервер Flask, REST/SSE API, Авторизація та Клієнтський UI
- **Статус**: `IDLE (DONE)`
- **Останнє оновлення**: `2026-12-14 11:36`
- **Поточне / Останнє завдання**: Впроваджено голографічний індустріальний HUD-дизайн (`#00e5ff` ціан + `#ffb300` бурштин, жива багатошарова сцена `.hud-backdrop`, перспективна скляна сітка, анімовані PCB-доріжки, гексагональні значки `.hex-badge-*`, радар `.hud-radar`, еквалайзер `.hud-equalizer`, спільний модуль `hud-fx.js`, синхронізовані графіки Chart.js, `?v=0.9.0`) на `/` та `/dashboard`.
- **Остання перевірка**: `~/AI/sg-venv/bin/pytest -v tests/test_backend.py` — `160 passed` (`20.08s`), `~/AI/sg-venv/bin/ruff check server/webapp.py tests/test_backend.py` — `All checks passed!`, JS синтаксис (`cjs`) 4/4 OK, DOM ID без дублікатів (`index.html` 225, `dashboard.html` 280), CSS дужки збалансовані, 0 російських символів, 0 хардкоду IP/MAC.
- **Нотатка для сусідів**: Для застосування оновлених Jinja2-шаблонів (`?v=0.9.0`) на живому сервері потрібен перезапуск `systemctl --user restart smartgarage`. Маршрути `webapp.py` та `api.js` збережені без змін.
