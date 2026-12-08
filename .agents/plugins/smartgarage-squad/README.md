# SmartGarage Squad — Постійна команда субагентів

Цей плагін закріплює за проєктом **SmartGarage** постійну команду із **6 спеціалізованих субботів** (системні профілі зберігаються у `.agents/plugins/smartgarage-squad/profiles/`) на чолі з **Головним Координатором** (основний агент у чаті).

## Склад постійної бригади

| Суббот (`TypeName`) | Напрямок | Зона відповідальності | Картка стану |
|---|---|---|---|
| `sg-core` | Ядро, Автоматизація, Пам'ять, Telegram | `server/core/`, `server/automation/`, `server/storage/`, `presence.py`, `telegram_bot.py`, `mqtt_bridge.py`, `server/memory/` | `.agents/board/sg-core.md` |
| `sg-hardware` | Залізо, ESP32-S3, CC1101 433 МГц, Сенсори | `esp32/`, `server/devices/{esp32,rf_manager,bluetooth_sensor,projector}.py`, `device_service.py`, `auth.py` (`X-ESP32-Key`) | `.agents/board/sg-hardware.md` |
| `sg-voice-audio` | Голос, ШІ, 2 колонки (`JX-BT` / `JBL`), Анти-РУ | `server/voice/`, `bluetooth_speaker.py`, `server/ai/`, `processor.py`, `ytmusic_service.py`, `radio_service.py` | `.agents/board/sg-voice-audio.md` |
| `sg-web-ui` | Веб-сервер Flask, REST/SSE API, Фронтенд | `server/webapp.py`, `server/templates/`, `server/static/{js,css}/` | `.agents/board/sg-web-ui.md` |
| `sg-config-ops` | Конфіги, Безпека шляхів, Systemd, CI/DevOps | `server/config.py`, `devices_config.py`, `paths.py`, `audit.py`, `config/`, `scripts/`, `.github/workflows/` | `.agents/board/sg-config-ops.md` |
| `sg-qa-auditor` | Наскрізні E2E-тести, Герметичність, ВТК | `tests/conftest.py`, `tests/test_e2e_smartgarage.py`, фінальний аудит `pytest`, `ruff`, `mypy`, `pio`, `smoke.sh` | `.agents/board/sg-qa-auditor.md` |

## Як субботи діляться роботою між собою

1. **Прямий зв'язок у реальному часі (`send_message`)**: Координатор передає активним субботам `conversationId` суміжних колег, і вони напряму повідомляють один одного про зміни API, полів телеметрії, MQTT-топіків чи конфігів.
2. **Спільна дошка синхронізації (`.agents/board/CONTRACTS_SYNC.md`)**: Перед початком роботи кожен суббот читає останні записи сусідів, а після виконання задачі публікує свої контрактні зміни для врахування іншими напрямками та оновлює власну картку `.agents/board/<bot>.md`.

## Як слідкувати за бригадою

- Відкрити живу веб-арену Гаражного Штабу: `http://localhost:5000/squad` (маршрут стану: `GET /api/squad/state`).
- Надіслати живу репліку у стрічку штабу: `./scripts/squad_say.sh <from_bot> <to_bot> "<текст>" [kind]`.
- Запустити термінальне табло: `./scripts/squad_status.sh` (або в живому режимі: `watch -n 3 ./scripts/squad_status.sh`).
- Відкрити спільну стрічку обміну змінами: `.agents/board/CONTRACTS_SYNC.md`.
- Запитати Координатора у чаті: *«Покажи статус субботів»*.
