# Картка суббота: `sg-web-ui`

- **Напрямок**: Веб-сервер Flask, REST/SSE API, Авторизація та Клієнтський UI
- **Статус**: `IDLE (DONE)`
- **Останнє оновлення**: `2026-12-16 21:36`
- **Поточне / Останнє завдання**: Додано перегляд веб-камери ноутбука (`/dev/video0`) через `gst-launch-1.0`:
  - `server/webapp.py`: `GET /api/camera/snapshot` (одиночний JPEG через `subprocess.run`, чесний `503` при недоступності/TESTING без моку), `GET /api/camera/stream` (живий MJPEG 640×480 @ 8fps із `threading.Lock()` та гарантованим `terminate()`/`kill()` у `finally`), `GET /camera`.
  - `server/templates/index.html`, `app.js`, `style.css` (`?v=1.0.2`): блок `#ovCameraCard` («📷 Камера ноутбука (Live)») на вкладці «Огляд» із кнопками `▶ Увімкнути відео`, `⏹️ Стоп`, `📸 Кадр` та кнопками тесту реле під відео (`💡 Світло Підвал (RF)` → `POST /api/rf/relays/basement_light/test`, `💡 Світло Гараж`, `💨 Витяжка`).
  - `server/templates/dashboard.html`, `dashboard.js`, `dashboard.css` (`?v=0.9.2`): картка `#dashCameraCard` («📷 Камера (Live)») прямо на дашборді під хаб-плитками з кнопками `▶ Відео`, `⏹️ Стоп`, `📸 Кадр` і швидким тестом `💡 Світло Підвал (RF)`.
  - `tests/test_backend.py`: додано `test_camera_snapshot_stream_and_ui_contract`.
- **Остання перевірка**: `~/AI/sg-venv/bin/pytest -v tests/test_backend.py` — `162 passed` (1 фоновий `ERROR` на `conftest.py` через запис живого сервісу у `devices/presence_devices.json`; ізольовано `test_camera_snapshot_stream_and_ui_contract` — `1 passed in 0.43s`), `~/AI/sg-venv/bin/ruff check server/webapp.py tests/test_backend.py` — `All checks passed!`.
- **Нотатка для сусідів**: Для застосування оновлених Jinja2-шаблонів (`?v=0.9.0`) на живому сервері потрібен перезапуск `systemctl --user restart smartgarage`. Маршрути `webapp.py` та `api.js` збережені без змін.
