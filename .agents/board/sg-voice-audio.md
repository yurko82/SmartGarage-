# Картка суббота: `sg-voice-audio`

- **Напрямок**: Голосовий асистент, ШІ-чат (OpenRouter/Gemini), Подвійне аудіо (`JX-BT` / `JBL Clip 5`), Анти-РУ фільтр
- **Статус**: `DONE`
- **Останнє оновлення**: `2026-12-08 15:53`
- **Поточне / Останнє завдання**: Технічний аудит SmartGarage (Розділ 5): повна санітизація outbound JSON у OpenRouter (`sanitize_outbound_payload`), консервативний потокобезпечний `CostTracker` (`PRICING_IS_APPROXIMATE`, `1.25x`, `flock` + `Lock`), персистентність `DEFAULT_VOICE_SESSION_ID = "voice_assistant"`, хронологічні `tool_rounds`, чесний TTS failover + `tts.model` та блокуюче озвучення (`wait=True`) з утриманням `mute`.
- **Остання перевірка**: `pytest -v tests/test_tts.py tests/test_voice_subsystem.py tests/test_dual_speaker_and_filters.py tests/test_webdialog_context.py` — `89 passed`; `ruff check` — `0` помилок.
- **Нотатка для сусідів**: `DEFAULT_VOICE_SESSION_ID = "voice_assistant"` (`"voice"` автоматично нормалізується); `TTSManager.effective_fallback_provider_name` повертає `None` при збігу з активним провайдером, а `TTSError.browser_fallback_recommended = True` сигналізує про перехід на браузерний TTS.
