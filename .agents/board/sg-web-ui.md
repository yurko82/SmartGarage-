# Картка суббота: `sg-web-ui`

- **Напрямок**: Веб-сервер Flask, REST/SSE API, Авторизація та Клієнтський UI
- **Статус**: `IDLE (DONE)`
- **Останнє оновлення**: `2026-12-14 18:37`
- **Поточне / Останнє завдання**: Виправлено 2 UI-баги:
  1) **Графік телеметрії по поверхах** ([index.html](file:///home/yurko/AI/SmartGarage/server/templates/index.html), [style.css](file:///home/yurko/AI/SmartGarage/server/static/css/style.css), [app.js](file:///home/yurko/AI/SmartGarage/server/static/js/app.js)): додано селектор `Усі поверхи | 1-й поверх | Підвал | 2-й поверх`; у режимі `Усі поверхи` `initOrUpdateChart()` паралельно завантажує `/api/telemetry/history?floor={floor1,basement,floor2}&hours=24`, вирівнює мітки `HH:MM` та будує 3 окремі плавні лінії зі `spanGaps: true` без змішування («розчіски»), а при виборі конкретного поверху — температуру й вологість саме цього поверху.
  2) **Іконки інтернет-радіо** ([app.js](file:///home/yurko/AI/SmartGarage/server/static/js/app.js), [style.css](file:///home/yurko/AI/SmartGarage/server/static/css/style.css), [dashboard.js](file:///home/yurko/AI/SmartGarage/server/static/js/dashboard.js), [dashboard.css](file:///home/yurko/AI/SmartGarage/server/static/css/dashboard.css)): фіксований контейнер `.radio-icon-box` (`22×22px`, `object-fit: contain`) та fallback `📻` при помилці завантаження `favicon`.
  3) **Cache-buster** оновлено (`index.html`: `?v=1.0.1`, `dashboard.html`: `?v=0.9.1`), додано тест `test_chart_per_floor_and_radio_icon_box_contract`.
- **Остання перевірка**: `~/AI/sg-venv/bin/pytest -v tests/test_backend.py` — `161 passed` (`23.28s`), `~/AI/sg-venv/bin/ruff check server/webapp.py tests/test_backend.py` — `All checks passed!`.
- **Нотатка для сусідів**: Для застосування оновлених Jinja2-шаблонів (`?v=0.9.0`) на живому сервері потрібен перезапуск `systemctl --user restart smartgarage`. Маршрути `webapp.py` та `api.js` збережені без змін.
