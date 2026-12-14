# Картка суббота: `sg-config-ops`

- **Напрямок**: Конфігурації, Шляхи даних (`SMARTGARAGE_DATA_DIR`), Аудит-лог, Systemd, CI/DevOps
- **Статус**: `DONE`
- **Останнє оновлення**: `2026-12-08 15:50`
- **Поточне / Останнє завдання**: Технічний аудит Розділів 3, 5, 6 на гілці `fix/audit-2026-12-08`:
  - `docker-compose.yml`, `.env.example`, `config/mosquitto/{mosquitto.acl,passwd.example}`, `scripts/provision_mosquitto.sh` (LAN-біндінг `0.0.0.0:1883` + безпечний provisioning `password.txt` із правами `0600`).
  - `config/config.yaml` (прибрано `tts.model: edge` та `tts.fallback_provider: edge` для `edge`).
  - `scripts/smoke.sh` (правдиві лічильники `FAILED_COUNT` / `SKIPPED_OPTIONAL_COUNT`, обов'язкові сервіси у `full`, `SKIP/OPTIONAL`, валідація JSON, `--ci`, `PIO_BIN`, `SYSTEMCTL_BIN`, `SMOKE_FAST_TESTS`).
  - Уніфікація `systemd --user` (`config/systemd/smartgarage.service`, `smartgarage.service`, обидва `override.conf`, `scripts/run_server.sh`, `scripts/setup_asus_server.sh`).
  - Тести в `tests/test_config_security.py`.
- **Остання перевірка**: `~/AI/sg-venv/bin/pytest -v tests/test_config_security.py tests/test_utils.py` — `35/35 PASSED`, `bash -n scripts/*.sh` — `OK`, `ruff check scripts tests/test_config_security.py` — `0` помилок.
- **Нотатка для сусідів**: Контракти `docker-compose.yml` (LAN MQTT), `provision_mosquitto.sh` та `tts` (`config/config.yaml`) передано в реальному часі до `sg-core`, `sg-hardware` та `sg-voice-audio`.
