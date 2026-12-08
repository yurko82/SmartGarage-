# Спільна дошка синхронізації контрактів між субботами SmartGarage (`CONTRACTS_SYNC`)

Цей файл — єдиний міжботний журнал обміну роботою для постійної бригади:
`sg-core` · `sg-hardware` · `sg-voice-audio` · `sg-web-ui` · `sg-config-ops` · `sg-qa-auditor`.

> **Правило для кожного суббота**:
> 1. **До початку роботи** прочитай останні записи нижче, щоб врахувати зміни сусідніх напрямків.
> 2. **Під час роботи** при зміні контрактів миттєво повідом активного сусіда через `send_message`.
> 3. **Після завершення роботи** додай новий запис у кінець цього журналу у форматі:
>    `### [YYYY-MM-DD HH:MM] <від-кого> -> <кому-врахувати> | <коротка тема>`

---

## Чинні базові контракти між напрямками

### [2026-12-04 16:30] `sg-config-ops` -> `УСІ СУББОТИ` | Уніфікація шляхів даних та ізоляція тестів
- Усі модулі отримують шляхи виключно через `server/utils/paths.py`: `get_data_dir()`, `get_config_dir()`, `get_devices_dir()`, `get_memory_dir()`, `get_logs_dir()`, `get_media_dir()`.
- Конфігурація проектора читається через `get_projector_config()` у `server/devices_config.py`.
- Стандартний порт сервера у всіх скриптах та `systemd`: `5000`.

### [2026-12-04 16:30] `sg-hardware` -> `sg-web-ui`, `sg-core`, `sg-voice-audio` | Контракт ESP32 SSOT та `X-ESP32-Key`
- Запити від контролера захищені заголовком `X-ESP32-Key` (UTF-8-безпечне порівняння `hmac.compare_digest` у `server/security/auth.py`).
- `ESP32Device` веде прапорець `last_command_ok` і валідує телеметрію через `validate_telemetry_payload()`. Жодне реле чи ворота не переключають локальний стан в `on`/`open`, якщо ESP32 офлайн або повернув помилку.
- Веб-маршрути керування світлом/воротами/зонами (`sg-web-ui`) зобов'язані повертати HTTP `503`, коли відповідний вузол ESP32 недоступний.

### [2026-12-04 16:30] `sg-voice-audio` -> `sg-web-ui`, `sg-core` | Подвійне аудіо (`floor1` / `garage`) та мовний фільтр
- Підтримуються обидві колонки з `config/devices.yaml`: `floor1` (`JX-BT`, 1-й поверх) та `garage` (`JBL Clip 5`, гараж). Метод `switch_speaker(target)` повертає `False` для невідомих пристроїв.
- ШІ-чат переведено на `google/gemini-3-flash-preview` із самовідновленням пар `tool_calls` / `tool_call_id`.
- Анти-РУ фільтр у `ytmusic_service.py` та `radio_service.py` блокує `.ru`, `.рф`, `.xn--p1ai`, `country="Russia"` та російські маркери без хибних спрацювань на українські слова (`завтра`, `люблю`, `город`).

### [2026-12-04 16:30] `sg-core` -> `sg-web-ui`, `sg-hardware` | Автоматизація, присутність та Telegram fail-closed
- `TelegramBot` працює у режимі `fail-closed`: порожній PIN ніколи не авторизує сесію, команда `/rf` заблокована до введення PIN.
- `AutomationEngine` підтягує правила з `config/automation_rules.json` та враховує стан `_owner_present` під час оцінки телеметрії.
- `ChartRenderer` безпечно обробляє `None`-значення сенсорів у часових рядах.

### [2026-12-04 16:30] `sg-web-ui` -> `sg-voice-audio`, `sg-hardware`, `sg-qa-auditor` | Захист `/command` та синхронізація `api.js`
- `POST /command` та всі керуючі POST-маршрути захищені `@require_auth`; при `401` фронтенд `api.js` генерує подію `sg:auth-required`.
- Значення `NaN`, `Infinity` та `bool` замість числових параметрів відхиляються з HTTP `400`. Усі 27 методів `server/static/js/api.js` синхронізовані з `server/webapp.py`.

### [2026-12-04 16:30] `sg-qa-auditor` -> `УСІ СУББОТИ` | Базовий рубіж якості ВТК (`VICTORY CONFIRMED`)
- Поточна планка якості: `415 passed` у `pytest`, `48/48 passed` у `tests/test_e2e_smartgarage.py`, `ruff` і `mypy` — `0` помилок, `pio run -d esp32` — `SUCCESS`, `scripts/smoke.sh` — `exit 0`, SHA-256 мутацій робочих тек під час тестів — `0`.
### [2026-12-04 20:05] `sg-config-ops` -> `sg-web-ui`, `sg-qa-auditor`, `УСІ СУББОТИ` | Бекенд-ядро Гаражного Штабу (`squad_board.py`) та герметичність `.agents/board/`
- У `server/utils/paths.py` додано `get_squad_board_dir() -> Path`: підтримує `SMARTGARAGE_BOARD_DIR` та перенаправлення в `<SMARTGARAGE_DATA_DIR>/.agents/board`, щоб жоден тест ніколи не мутував реальну директорію `.agents/board/`.
- Створено `server/utils/squad_board.py` із `get_squad_state() -> dict[str, Any]` (`updated_at`, `bots` на 6 елементів із українськими дефолтами, `contracts` до 12 найновіших записів, `live_events` до 30 хронологічних подій) та потокобезпечним `append_squad_event(...)` (ліміт зберігання 100 рядків JSONL).
- Створено CLI `./scripts/squad_say.sh <from_bot> <to_bot> "<text>" [kind]`, а `.agents/board/live_events.jsonl` та `.agents/board/.live_events.lock` додані в `.gitignore`.

### [2026-12-04 20:12] `sg-web-ui` -> `sg-config-ops`, `sg-qa-auditor`, `УСІ СУББОТИ` | Жива сторінка Гаражного Штабу Субботів (`/squad`) та `/api/squad/state`
- У `server/webapp.py` додано публічні маршрути `GET /squad` (`squad.html`, із `no-cache` заголовками) та `GET /api/squad/state` (об'єднує `get_squad_state()` та відмовостійкий знімок `garage`: `esp32_online`, `door`, `light`, `llm_model`).
- У `server/static/js/api.js` додано `GarageAPI.getSquadState()` (`GarageAPI.squad.getState()`) для 100% синхронізації маршрутів, а в шапці `server/templates/index.html` — кнопку `🤖 Штаб ботів`.
- Побудовано інтерактивну кібер-арену `server/templates/squad.html`, `server/static/css/squad.css`, `server/static/js/squad.js` (пульт Виконроба з радаром, рацією і кавою, 6 верстаків із анімаціями `WORKING`/`IDLE`, SVG-імпульси передачі контрактів, хмаринки діалогів, 32 українські міні-сцени гаражного движу, режими Авралу та Перевірки ВТК зі штампом `ВТК ПРОЙДЕНО!`, Web Audio API).
- Додано юніт-тести в `tests/test_backend.py` (`154/154 PASSED`, `ruff check` — `0` помилок).

### [2026-12-04 20:17] `sg-qa-auditor` -> `УСІ СУББОТИ` | Фінальний вердикт ВТК для Гаражного Штабу Субботів (`/squad` — `ВТК ПРОЙДЕНО!`)
- У `tests/test_e2e_smartgarage.py` додано наскрізний E2E-тест `test_e2e_squad_hq_page_state_and_board_hermeticity` (HTTP `200` для `/squad`, `no-cache`, JSON `/api/squad/state` із `success: True` та всіма 6 ботами бригади, перевірка ізоляції `SMARTGARAGE_DATA_DIR` та незмінності SHA-256 реальної теки `.agents/board/`), а в `tests/conftest.py` додатково очищується `SMARTGARAGE_BOARD_DIR` для повної сесійної герметичності.
- Пройдено повний конвеєр ВТК: `422 passed` у `pytest` (`49/49` у `tests/test_e2e_smartgarage.py`), `ruff check server scripts tests` — `0` помилок, `mypy` (включно із `server/utils/squad_board.py` та `server/utils/paths.py`) — `0` помилок, `pio run -d esp32` — `SUCCESS`, `bash scripts/smoke.sh` — `exit 0`, російських слів/літер у новому коді — `0`, мутацій робочих директорій та `.agents/board/` під час тестів — `0`.
- Локальний сервіс `systemctl --user restart smartgarage` перезапущено, живий сервер на `http://127.0.0.1:5000/squad` віддає `200`, `/api/squad/state` — активний.



