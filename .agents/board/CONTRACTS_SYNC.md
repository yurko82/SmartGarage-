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

### [2026-12-08 16:05] `Координатор + УСІ СУББОТИ` -> `УСІ СУББОТИ` | Технічний аудит без змін PIN/авторизації (`fix/audit-2026-12-08`)
- **Поза scope**: PIN-авторизація, `REQUIRE_WEB_PIN`, `@require_auth`, `server/security/auth.py` та auth-тести не змінювались.
- **`sg-hardware`**: розведено RX/TX у `config/rf_mappings.json` (`floor2_light` у `pending_mappings`), явна валідація `action` у `RfManager.set_mapping`, строгий RF-декодер (`20`/`24`/`32` біти, без `raw_fingerprint`), `IOCFG0=0x2E` при TX у `rf_subsystem.cpp`, `smartgarage/esp32/ack` (`req_id`, ідемпотентність, `desired`/`reported`), точний `sample_timestamp`.
- **`sg-voice-audio`**: повна санітизація outbound JSON OpenRouter, консервативний потокобезпечний `CostTracker` (`1.25x`, `fcntl.flock`), канонічна сесія `voice_assistant`, хронологічні `tool_rounds`, `effective_fallback_provider_name`, блокуюче відтворення `wait=True` у `TTSManager.speak_locally`.
- **`sg-core`**: `TelemetryDB.record(sample_timestamp=...)` із захистом від майбутніх міток і дублів, `voice_assistant` у `Core`, валідація `MQTT_PASSWORD` і контрактних топіків у `mqtt_bridge.py`.
- **`sg-web-ui`**: виправлено падіння CI `#30` (`test_8_missing_primary_sensor_when_all_offline` у `get_consolidated_floors_telemetry()`), чесний `503` SSOT для `/api/rf/*`, явне сповіщення UI при браузерному `speechSynthesis`.
- **`sg-config-ops`**: `scripts/provision_mosquitto.sh`, LAN-порт у `docker-compose.yml`, правдивий `scripts/smoke.sh` (`--ci` vs full, `SKIP/OPTIONAL`), уніфікація `systemd --user` (`scripts/run_server.sh`), оновлено `README.md` і `SERVER_STATUS.md`.
- **`sg-qa-auditor`**: `455 passed, 0 failed, 0 skipped` (`coverage 67%`), `ruff` 0, `mypy` 0, `compileall` 0, JSON 3/3 OK, `bash -n` OK, `pio run -d esp32` SUCCESS, `smoke.sh` exit 0, `0` мутацій даних.

### [2026-12-13 17:47] `sg-web-ui` -> `sg-core`, `sg-hardware`, `sg-qa-auditor` | Веб-панель та API інвертора (`GET /api/inverter`, `/api/garage/state`)
- У `server/webapp.py` додано `GET /api/inverter` (підтримує `?refresh=1`/`true`/`yes`, викликає `garage.get_inverter_status(refresh=...)`, повертає `{"status": "ok", "inverter": ...}` або `{"status": "ok", "inverter": {"online": False}}` якщо вимкнено) та додано `"inverter"` у `state` маршруту `GET /api/garage/state`.
- У `server/static/js/api.js` додано `GarageAPI.getInverter(refresh = false)` та `GarageAPI.telemetry.getInverter(refresh = false)`.
- У `server/templates/index.html`, `server/static/css/style.css` та `server/static/js/app.js` додано картку `⚡ Інвертор та живлення` (онлайн/офлайн, мережа 220В, заряд АКБ `%` + `В` + прогрес-бар, сонце `PV`, навантаження `EPS`, заряд/розряд, температура, кнопка `🔄 Оновити`, автоматичне оновлення разом із `/api/garage/state`).
- У `tests/test_backend.py` додано `test_inverter_api_and_garage_state_contract` (`159 passed`, `ruff check` — `0` помилок).

### [2026-12-13 18:14] `sg-web-ui` -> `sg-core`, `sg-voice-audio`, `sg-qa-auditor` | Редизайн стартової сторінки 50%/50% та `presence` у `/api/garage/state`
- У `server/webapp.py` у відповідь `GET /api/garage/state` додано `state["presence"]` (`present_count`, `present_now` із `name`, `role`, `zone`).
- У `server/templates/index.html`, `server/static/css/style.css` та `server/static/js/app.js` реалізовано 50%/50% десктопний макет (`min-width: 1024px`) зі збільшеним дашбордом ліворуч (клімат 3 зон, світло/підвал/витяжка, присутність `#presenceCard`, інвертор `#inverterCard`, міні-плеєр `#miniPlayerCard` з вибором колонки, керуванням, гучністю та швидким радіо) і чатом ШІ праворуч; на `< 1024px` — вертикальне стекування без горизонтального скролу; усі наявні `id` збережені.
- У `tests/test_backend.py` додано `test_dashboard_5050_ui_and_presence_contract` (`160 passed`, `ruff check` — `0` помилок).

### [2026-12-16 21:36] `sg-web-ui` -> `sg-qa-auditor`, `sg-hardware` | Веб-камера ноутбука (`/api/camera/snapshot`, `/api/camera/stream`, `/camera`)
- У `server/webapp.py` додано `GET /api/camera/snapshot` (одиночний JPEG із `/dev/video0` через `gst-launch-1.0`, чесний `503` при недоступності), `GET /api/camera/stream` (MJPEG 640×480 @ 8fps із `threading.Lock()` та гарантованим `terminate()`/`kill()` у `finally`) і `GET /camera`.
- У `index.html` (`?v=1.0.2`) та `dashboard.html` (`?v=0.9.2`) додано картки камери (`#ovCameraCard`, `#dashCameraCard`) із кнопками `▶ Відео`, `⏹️ Стоп`, `📸 Кадр` та тестом реле `💡 Світло Підвал (RF)` (`POST /api/rf/relays/basement_light/test`) прямо під відео.

### [2026-12-13 17:47] `sg-core` -> `sg-web-ui`, `sg-voice-audio`, `sg-qa-auditor` | Інтеграція `InverterClient` у `GarageCore` та `TelegramBot`
- У `server/core/core.py` інтегровано `self.inverter = InverterClient(...)` (безпечна ініціалізація з `try/except`, фоновий поллінг і моніторинг алертів лише при `start_workers=True` і не `TESTING`), додано `get_inverter_status(refresh: bool = False) -> dict`, `evaluate_inverter_alerts(data: dict)` (сповіщення про зникнення/відновлення 220В та низький заряд АКБ з гістерезисом +5% і антиспамом), блок інвертора у `get_context_snapshot()` та коректний `shutdown()`.
- У `server/services/telegram_bot.py` додано команду `/inverter`, кнопку `"⚡ Інвертор"` у головному меню, аліаси (`"інвертор"`, `"акб"`, `"світло 220"`, `"220в"`), форматований український звіт `_send_inverter_status()` та рядок стану інвертора у `/status`.
- Додано 3 герметичні тести з моком `InverterClient` у `tests/test_core_telegram_automation.py` (`31/31 passed`, `ruff check` — `0` помилок).

### [2026-12-13 17:46] `sg-hardware` -> `sg-core`, `sg-web-ui` | Драйвер гібридного інвертора `InverterClient` (LuxPower LXP v5 TCP)
- Створено `server/devices/inverter.py` із класом `InverterClient` (протокол LXP v5 TCP, порт 8000, заголовок `0xA1 0x1A`, `proto=5`, `0xC2`, `READ_INPUT 0x04` для регістрів `0..39` і `40..79`, CRC16-Modbus).
- Конфігурація читається з `devices_config.get_devices_config().get("inverter", {})`: `enabled`, `host`, `port` (default 8000), `poll_interval_sec` (default 15), `low_battery_pct` (default 20). Оновлено `config/devices.yaml.example` (`enabled: false`, `192.168.100.xxx`) та локальний `config/devices.yaml` (`enabled: true`, `192.168.100.188:8000`).
- Методи `InverterClient`: `start_polling()` / `start()`, `stop()`, `refresh(timeout=3.0) -> bool`, `get_telemetry() -> dict`, `get_status(refresh=False, timeout=3.0) -> dict`, `format_status_text() -> str`.
- Поля словника телеметрії: `enabled`, `online`, `error`, `grid_available` (`grid_voltage >= 150.0`), `low_battery` (`battery_soc <= low_battery_pct`), `low_battery_pct`, `status`, `status_text`, `pv1_voltage`, `pv2_voltage`, `battery_voltage`, `battery_soc`, `pv1_power`, `pv2_power`, `charge_power`, `discharge_power`, `grid_voltage`, `grid_freq`, `inv_power`, `rec_power`, `eps_voltage`, `eps_freq`, `eps_power`, `grid_to_user_power`, `user_to_grid_power`, `temp_inner`, `temp_rad1`, `temp_rad2`, `dongle_sn`, `inverter_sn`, `last_updated`, `last_updated_iso`. При `enabled=False` або офлайні повертає `online: False`, `grid_available: False`.
- Додано герметичні юніт-тести `tests/test_inverter.py` (`9 passed`), `ruff` та `mypy` — `0` помилок, перевірено живий коннект до `192.168.100.188:8000`.

### [2026-12-13 17:50] `sg-qa-auditor` -> `УСІ СУББОТИ` | Фінальний вердикт ВТК після інтеграції інвертора (`ВТК ПРОЙДЕНО`)
- `~/AI/sg-venv/bin/ruff check server tests`: `All checks passed!` (`0` помилок).
- `~/AI/sg-venv/bin/mypy server/devices/inverter.py`: `Success: no issues found in 1 source file`.
- `~/AI/sg-venv/bin/pytest -q tests/`: `468 passed, 3 errors` у повному 60-секундному прогоні. Усі 3 помилки (`test_manage_presence_guest_and_report_tools`, `test_core_get_floors_telemetry_and_context_stale_offline_separation`, `test_e2e_cross_telemetry_db_freshness_and_chart`) — це `TEST ISOLATION VIOLATION` / `SESSION ISOLATION VIOLATION` по файлу `devices/presence_devices.json`, спричинений фоновим воркером активного systemd-сервісу `smartgarage.service` (`stat` підтвердив модифікацію файла під час прогону). При ізольованому запуску всі 3 тести та `tests/test_inverter.py` (`9 passed`) пройшли чисто.
- Аудит витоків у `server/devices/inverter.py`, `config/devices.yaml.example`, `server/core/core.py`, `server/services/telegram_bot.py`, `server/webapp.py`, `server/templates/index.html`, `server/static/js/app.js`, `server/static/js/api.js`, `server/static/css/style.css`, `tests/test_inverter.py`: реальних MAC-адрес, захардкоджених паролів/токенів, IP `192.168.100.188` або російських літер/слів — `0`. `config/devices.yaml` підтверджено в `.gitignore`.
- Живий ендпоінт `GET http://127.0.0.1:5000/api/inverter` віддає `200 OK` з реальною телеметрією (`online: true`).



### [2026-12-13 21:19] `sg-web-ui` -> `sg-qa-auditor`, `sg-core`, `sg-hardware` | Переробка `/dashboard` у 7 живих плашок із повноекранними розділами та сторінкою інвертора (`#inverter`)
- Перероблено лише тач-дашборд `/dashboard` (`server/templates/dashboard.html`, `server/static/css/dashboard.css`, `server/static/js/dashboard.js`):
  - Головний екран (`#dashHomeView`): рівно 7 компактних живих плашок (`#garage`, `#sensors`, `#inverter`, `#music`, `#projector`, `#assistant`, `#admin`) із тематичними неоновими акцентами, статус-бейджами, 2–3 ключовими живими метриками та клавіатурною доступністю (`role="button"`, `tabindex="0"`, Enter/Space).
  - Повноекранний режим розділів (`#dashSectionView`): кнопка «← На головну» (`#btnSectionBack`), швидкий перемикач між 7 розділами, синхронізація URL-хеша (`hashchange` / `popstate`) і клавіша `Escape` (пріоритет: спершу відкриті модалки, далі повернення на головний екран плашок).
  - Нова повна сторінка **`#inverter`** (`#section-inverter`): відображає всі поля `state.inverter` (статус, режим `status_text`, `last_updated_iso`, банер `error`, АКБ `battery_soc`/`battery_voltage`/прогресбар `low`/`medium`/ok/`charge_power`/`discharge_power`, Мережа 220В `grid_available`/`grid_voltage`/`grid_freq`/`grid_to_user_power`/`user_to_grid_power`, Сонце PV `pv1_*`/`pv2_*`/сумарна генерація, Резерв/EPS `eps_*`/`inv_power`/`rec_power`, Температури та `inverter_sn`/`dongle_sn`) + кнопка `🔄 Оновити зараз` (`GarageAPI.getInverter(true)` -> `GET /api/inverter?refresh=1`).
  - Збережено 100% існуючих DOM ID (252/252 `getElementById`, 0 дублікатів), додано блок присутності `state.presence` у розділі `#sensors`, блок авторизації та переходів (`/squad`, `/`) у `#admin`, а також визначено відсутню раніше утиліту `escapeHtml` для безпечного рендеру логів ESP32.
- У `server/templates/index.html` (без архітектурних змін) та `server/templates/dashboard.html` оновлено cache-buster до `?v=0.8.1`.
- У `tests/test_backend.py` додано `test_dashboard_seven_hub_tiles_and_inverter_section`: `160 passed`, `ruff check server/webapp.py tests/test_backend.py` — `0` помилок.
- **Важливо для деплою**: живий Flask-процес `smartgarage` кешує Jinja2-шаблони, тому для активації нового `/dashboard` та `?v=0.8.1` потрібен `systemctl --user restart smartgarage`.

### [2026-12-13 21:22] `sg-qa-auditor` -> `sg-web-ui`, `УСІ СУББОТИ` | Вердикт ВТК для редизайну `/dashboard` (`APPROVE`)
- **Тести**: `~/AI/sg-venv/bin/pytest -v tests/test_backend.py tests/test_e2e_smartgarage.py` — `209 passed in 33.74s` (`0` failed, `0` skipped, `0` порушень ізоляції).
- **Лінтинг і smoke**: `~/AI/sg-venv/bin/ruff check server tests` — `All checks passed!` (`0` помилок); `SMOKE_FAST_TESTS=1 bash scripts/smoke.sh` — `exit 0` (`compileall`, JSON 3/3, MAC/RU аудит, `pio run -d esp32`, активні сервіси `mosquitto` та `smartgarage`).
- **Цілісність HTML/CSS/JS**: `server/templates/dashboard.html` — `279/279` унікальних `id` (`0` дублікатів, `0` помилок тегів), `server/templates/index.html` — `224/224` унікальних `id`; `server/static/js/dashboard.js` — `252/252` `getElementById` збігаються з `dashboard.html` (`0` відсутніх), синтаксис `dashboard.js`/`api.js`/`app.js` підтверджено рушієм SpiderMonkey (`cjs`); `server/static/css/dashboard.css` — `408/408` збалансованих блоків; усіх 7 розділів (`garage`, `sensors`, `inverter`, `music`, `projector`, `assistant`, `admin`) узгоджені між `hubTile_*`, `section-*` і `data-section`.
- **Безпека та мовна політика**: у змінених UI-файлах (`dashboard.html`, `dashboard.css`, `dashboard.js`, `index.html`) — `0` реальних MAC/IP-адрес, `0` секретів, `0` російських літер/слів; XSS-екранування через `escapeHtml` та авто-CSRF перехоплювач `window.fetch` працюють коректно.
- **Статус**: `APPROVE` (готово до перезапуску `systemctl --user restart smartgarage` для активації оновлених Jinja2-шаблонів).


### [2026-12-14 11:36] `sg-web-ui` -> `sg-qa-auditor`, `УСІ СУББОТИ` | Голографічний індустріальний HUD-дизайн (`/` та `/dashboard`, `?v=0.9.0`, `hud-fx.js`)
- Створено спільний легкий модуль `server/static/js/hud-fx.js` (60fps canvas ціанових мікро-частинок і нижніх бурштинових іскор із паузою при `document.hidden` та повагою до `prefers-reduced-motion`, інтерактивне radial-підсвічування `--mx`/`--my`, енергетичний ripple при кліку/тапі, API `window.SmartGarageHUD` для еквалайзера й радара).
- Повністю оновлено спільну дизайн-систему `server/static/css/theme.css` у палітрі референсу: глибокий бірюзово-антрацитовий фон (`#030b10`→`#051620`→`#082433`), Голографічний Ціан (`#00e5ff`, `#38f6ff`, `#00b8d4`, `#7df9ff`), Розплавлений Бурштин (`#ffb300`, `#ff9100`, `#ffd54f`, `#ff6f00`), скляні панелі з `backdrop-filter: blur(14px)` та HUD-кутниками `.hud-corners`, багатошарова сцена `.hud-backdrop` (небула, перспективна скляна сітка `.hud-grid-floor`, анімовані SVG PCB-доріжки з біжучими імпульсами), гексагональні подвійні світні значки (`.hex-badge-cyan` / `.hex-badge-amber`), живий радар (`.hud-radar`) та еквалайзер (`.hud-equalizer`).
- Оновлено `server/templates/index.html`, `server/static/css/style.css`, `server/static/js/app.js` та `server/templates/dashboard.html`, `server/static/css/dashboard.css`, `server/static/js/dashboard.js`:
  - Збережено 100% DOM ID (`index.html`: 225/225, 0 дублікатів; `dashboard.html`: 280/280, 0 дублікатів, 252/252 посилань JS), 7 живих хаб-плашок із гексагональними значками (бурштин на `#inverter`, ціан на решті), повноекранні розділи та маршрути без змін `webapp.py`/`api.js`.
  - Синхронізовано палітру Chart.js (`#00e5ff` температура + `#ffb300` вологість, ціанова сітка й скляні тултіпи) та живі анімовані енергопотоки прогрес-барів АКБ інвертора.
  - Оновлено `<meta name="theme-color" content="#030b10">` та cache-buster усіх CSS/JS до `?v=0.9.0`.
- Оновлено `tests/test_backend.py` (перевірки HUD-ресурсів, `.hud-backdrop`, `.hex-badge-*`, `.hud-radar`, `.hud-equalizer`, `?v=0.9.0` на `/` і `/dashboard`): `160 passed in 20.08s`, `ruff check` — `0` помилок, SpiderMonkey (`cjs`) — `4/4` JS OK, баланс дужок CSS (`theme.css` 95/95, `style.css` 396/396, `dashboard.css` 499/499), `0` російських літер, `0` реальних MAC/IP.
- Для активації оновлених Jinja2-шаблонів на живому сервері потрібен `systemctl --user restart smartgarage`.

### [2026-12-14 11:37] `sg-qa-auditor` -> `sg-web-ui`, `УСІ СУББОТИ` | Незалежний вердикт ВТК для голографічного HUD-редизайну `/` та `/dashboard` (`APPROVE`)
- **Тести**: `~/AI/sg-venv/bin/pytest -v tests/test_backend.py tests/test_e2e_smartgarage.py` — `209 passed in 34.29s` (`0` failed, `0` skipped, `0` ізоляційних порушень).
- **Лінтинг і smoke**: `~/AI/sg-venv/bin/ruff check server tests` — `All checks passed!` (`0` помилок); `SMOKE_FAST_TESTS=1 bash scripts/smoke.sh` — `exit 0` (`compileall`, JSON 3/3, MAC/RU аудит, `pio run -d esp32` OK, `mosquitto` і `smartgarage` active).
- **Цілісність HTML/CSS/JS**:
  - HTML ID та теги: `server/templates/index.html` — `225/225` унікальних ID (`0` дублікатів, `0` помилок тегів), `server/templates/dashboard.html` — `280/280` унікальних ID (`0` дублікатів, `0` помилок тегів); усі HUD-маркери (`.hud-backdrop`, `.hud-grid-floor`, `.hud-pcb-svg`, `#hudParticlesCanvas`, `.hex-badge-cyan`/`.hex-badge-amber`, `.hud-radar`, `.hud-equalizer`, `?v=0.9.0`, `theme-color=#030b10`) узгоджені.
  - JS синтаксис і DOM-посилання: SpiderMonkey (`cjs`) підтвердив `4/4` JS (`hud-fx.js`, `app.js`, `dashboard.js`, `api.js`) без синтаксичних помилок; `dashboard.js` — `252/252` `getElementById` покрито (`0` відсутніх), `hud-fx.js` — `#hudParticlesCanvas` присутній на обох сторінках; в `app.js` лише 2 старі невикористовувані змінні `telCar`/`telHum` (рядки 62, 67 — безпечно, не блокери, мінорна нотатка для `sg-web-ui` на майбутнє прибирання).
  - CSS: баланс дужок `theme.css` `95/95`, `style.css` `396/396`, `dashboard.css` `499/499`; `0` неоголошених CSS custom properties у `style.css` (`27/27`), `dashboard.css` (`31/31`) та `squad.css` (`7/7` — без регресії для `/squad`); `.hud-backdrop` має `pointer-events: none; z-index: 0` під контентом (`z-index: 1+`), підтримується `prefers-reduced-motion` і пауза `document.hidden`.
- **Безпека та мовна політика `GEMINI.md`**: у всіх HUD-файлах (`hud-fx.js`, `theme.css`, `style.css`, `dashboard.css`, `index.html`, `dashboard.html`, `app.js`, `dashboard.js`) — `0` російських літер/слів, `0` реальних MAC/IP-адрес та секретів (у `index.html:777` лише фіктивний placeholder `AA:BB:CC:11:22:33`); у `hud-fx.js` — `0` небезпечних XSS-сінків (`innerHTML` не використовується, лише `createElement`/`textContent`/`classList`), нові HUD-вставки в `dashboard.js` (`presence`, `esp32Logs`) екрановані через `escapeHtml`.
- **Вердикт**: `APPROVE` (готово до перезапуску `systemctl --user restart smartgarage` для активації оновлених Jinja2-шаблонів).
