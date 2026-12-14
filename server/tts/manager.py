"""
Smart Garage - Centralized TTS Manager & Fallback Orchestrator
--------------------------------------------------------------
Керує життєвим циклом синтезу мовлення:
- Адаптери провайдерів: Edge TTS, HeyGen Voice Turbo, ElevenLabs Flash/Turbo.
- Ланцюг fallback: Основний провайдер -> Резервний локальний (Edge TTS) -> Сигнал браузеру.
- Нормалізація українського тексту (числа, одиниці виміру, контроль довжини).
- Короткоживучий TTL-кеш аудіофайлів.
- Відтворення на хостовому PipeWire / Bluetooth аудіовиході.
"""

import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.config import config
from server.tts.base import (
    TTSAuthError,
    TTSError,
    TTSProvider,
    TTSRateLimitError,
    TTSResult,
    TTSServerError,
    TTSTimeoutError,
    TTSVoiceInfo,
    TTSVoiceNotFoundError,
)
from server.tts.cache import DEFAULT_CACHE_DIR, TTSAudioCache
from server.tts.edge_provider import EdgeTTSProvider
from server.tts.elevenlabs_provider import ElevenLabsTTSProvider
from server.tts.heygen_provider import HeyGenTTSProvider
from server.tts.normalizer import normalize_ukrainian_text

logger = logging.getLogger("TTSManager")


class TTSManager:
    @property
    def settings_file(self) -> Path:
        if getattr(self, "_custom_settings_file", None):
            return self._custom_settings_file
        from server.utils.paths import get_memory_dir
        return get_memory_dir() / "tts_settings.json"

    @settings_file.setter
    def settings_file(self, val):
        self._custom_settings_file = Path(val) if val else None

    """Центральний координатор синтезу мовлення в системі Smart Garage."""

    def __init__(
        self,
        active_provider: str | None = None,
        fallback_provider: str | None = None,
        active_voice_id: str | None = None,
        max_text_length: int | None = None,
        cache_ttl_seconds: int | None = None,
        max_cache_items: int | None = None,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        timeout: float | None = None,
        max_retries: int | None = None,
        enabled: bool | None = None,
    ):
        tts_cfg = config.get("tts", {}) if isinstance(config, dict) else {}
        self.enabled = tts_cfg.get("enabled", True) if enabled is None else enabled
        self.active_provider_name = (active_provider or tts_cfg.get("provider", "edge")).lower().strip()
        raw_fb = fallback_provider if fallback_provider is not None else tts_cfg.get("fallback_provider", "edge")
        self.fallback_provider_name = str(raw_fb or "").lower().strip()
        self.active_voice_id = active_voice_id or tts_cfg.get("voice_id", "uk-UA-PolinaNeural")
        self.max_text_length = int(max_text_length or tts_cfg.get("max_text_length", 500))
        self.timeout = float(timeout or tts_cfg.get("timeout_seconds", 10.0))
        self.max_retries = int(max_retries or tts_cfg.get("max_retries", 2))

        ttl = int(cache_ttl_seconds or tts_cfg.get("cache_ttl_seconds", 3600))
        max_items = int(max_cache_items or tts_cfg.get("max_cache_items", 100))

        self.cache = TTSAudioCache(
            cache_dir=cache_dir,
            ttl_seconds=ttl,
            max_items=max_items,
        )

        self._custom_settings_file = None
        self._providers: dict[str, TTSProvider] = {}
        self._init_providers()
        self._load_settings(explicit_provider=active_provider, explicit_voice=active_voice_id)

    def _load_settings(self, explicit_provider: str | None = None, explicit_voice: str | None = None):
        """Loads persisted active provider and voice settings from disk."""
        try:
            if self.settings_file.exists():
                content = self.settings_file.read_text(encoding="utf-8").strip()
                if content:
                    data = json.loads(content)
                    if isinstance(data, dict):
                        saved_prov = data.get("active_provider")
                        if explicit_provider is None and saved_prov and saved_prov in self._providers:
                            self.active_provider_name = saved_prov
                        saved_voice = data.get("active_voice_id")
                        if explicit_voice is None and saved_voice:
                            self.active_voice_id = saved_voice
        except Exception as e:
            logger.warning(f"Не вдалося завантажити збережені налаштування TTS: {e}")

    def _save_settings(self):
        """Persists active provider and voice settings to disk."""
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "active_provider": self.active_provider_name,
                "active_voice_id": self.active_voice_id,
                "updated_at": time.time()
            }
            tmp = self.settings_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.settings_file)
        except Exception as e:
            logger.debug(f"Помилка збереження налаштувань TTS: {e}")

    def _init_providers(self):
        """Ініціалізує доступні провайдери з конфігурації та безпечного оточення."""
        # 1. Edge TTS (завжди доступний локальний / хмарний безкоштовний сервіс)
        edge_voice = self.active_voice_id if self.active_provider_name == "edge" else "uk-UA-PolinaNeural"
        self._providers["edge"] = EdgeTTSProvider(
            default_voice_id=edge_voice or "uk-UA-PolinaNeural",
            timeout=self.timeout,
            max_retries=self.max_retries,
        )

        # 2. HeyGen Voice Turbo
        heygen_key = os.environ.get("HEYGEN_API_KEY", "").strip()
        heygen_voice = self.active_voice_id if self.active_provider_name == "heygen" else None
        self._providers["heygen"] = HeyGenTTSProvider(
            api_key=heygen_key,
            default_voice_id=heygen_voice,
            timeout=self.timeout + 2.0,  # трохи більший таймаут для генерації WAV
            max_retries=self.max_retries,
        )

        # 3. ElevenLabs Flash/Turbo
        eleven_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        eleven_voice = self.active_voice_id if self.active_provider_name == "elevenlabs" else None
        tts_cfg = config.get("tts", {}) if isinstance(config, dict) else {}
        raw_model = str(tts_cfg.get("model") or "").strip()
        eleven_model = raw_model if (raw_model and raw_model.lower() != "edge") else "eleven_flash_v2_5"
        self._providers["elevenlabs"] = ElevenLabsTTSProvider(
            api_key=eleven_key,
            model=eleven_model,
            default_voice_id=eleven_voice,
            timeout=self.timeout,
            max_retries=self.max_retries,
        )

    def register_provider(self, name: str, provider: TTSProvider) -> None:
        """Реєструє або підміняє провайдер (корисно для тестів/моків)."""
        self._providers[name.lower()] = provider

    def get_provider(self, name: str) -> TTSProvider | None:
        return self._providers.get(name.lower())

    def set_active_provider(self, name: str) -> bool:
        """Встановлює активний провайдер синтезу з персистенцією."""
        clean = (name or "").lower().strip()
        if clean in self._providers:
            self.active_provider_name = clean
            self._save_settings()
            return True
        return False

    def set_active_voice(self, voice_id: str, provider_name: str | None = None) -> bool:
        """Встановлює активний ідентифікатор голосу з валідацією та персистенцією."""
        if not voice_id or not isinstance(voice_id, str):
            return False
        clean_voice = voice_id.strip()
        target_prov = (provider_name or self.active_provider_name).lower().strip()

        # Validate Ukrainian language compatibility
        if target_prov == "edge":
            if not clean_voice.startswith("uk-"):
                raise TTSVoiceNotFoundError(
                    f"Голос '{clean_voice}' не підтримує українську мову для Edge TTS (дозволені 'uk-UA-PolinaNeural', 'uk-UA-OstapNeural')"
                )

        self.active_voice_id = clean_voice
        self._save_settings()
        return True

    @property
    def effective_fallback_provider_name(self) -> str | None:
        """Повертає ім'я реального резервного серверного провайдера або None, якщо він збігається з основним."""
        fb = (self.fallback_provider_name or "").lower().strip()
        if not fb or fb == self.active_provider_name:
            return None
        return fb

    def get_providers_status(self) -> dict[str, Any]:
        """Повертає статус конфігурації провайдерів без розкриття секретних ключів."""
        eff_fb = self.effective_fallback_provider_name
        status = {
            "active_provider": self.active_provider_name,
            "fallback_provider": eff_fb,
            "effective_fallback_provider": eff_fb,
            "fallback_available": eff_fb is not None,
            "active_voice_id": self.active_voice_id,
            "max_text_length": self.max_text_length,
            "providers": {},
        }
        for name, prov in self._providers.items():
            voices = [v.to_dict() for v in prov.get_available_voices()]
            status["providers"][name] = {
                "name": name,
                "configured": prov.is_configured(),
                "available_voices_count": len(voices),
                "voices": voices,
            }
        return status

    def synthesize(
        self,
        text: str,
        provider_name: str | None = None,
        voice_id: str | None = None,
        use_cache: bool = True,
        **kwargs,
    ) -> TTSResult:
        """
        Головна точка входу для синтезу аудіо:
        1. Нормалізація українського тексту (числа, одиниці, ліміт довжини).
        2. Перевірка кешу.
        3. Спроба синтезу через вибраний/основний провайдер.
        4. У разі помилки — автоматичний fallback на резервний провайдер.
        5. Збереження результату в кеш.
        """
        if not self.enabled:
            raise TTSError("Синтез мовлення вимкнено в налаштуваннях")

        if not text or not text.strip():
            raise TTSError("Порожній текст для синтезу мовлення")

        clean_text = normalize_ukrainian_text(text, max_length=self.max_text_length)
        if not clean_text:
            raise TTSError("Порожній текст після нормалізації")

        chosen_prov_name = (provider_name or kwargs.get("provider") or self.active_provider_name).lower()
        primary_provider = self.get_provider(chosen_prov_name)
        if not primary_provider:
            logger.warning(f"Провайдер '{chosen_prov_name}' не знайдено, переходимо на '{self.fallback_provider_name}'")
            primary_provider = self.get_provider(self.fallback_provider_name)
            chosen_prov_name = self.fallback_provider_name

        chosen_voice = voice_id
        if not chosen_voice:
            if chosen_prov_name == self.active_provider_name:
                chosen_voice = self.active_voice_id
            else:
                prov_def = getattr(primary_provider, "default_voice_id", None)
                if isinstance(prov_def, str) and prov_def:
                    chosen_voice = prov_def
                else:
                    chosen_voice = self.active_voice_id

        # Перевірка кешу
        content_type = "audio/wav" if chosen_prov_name == "heygen" else "audio/mpeg"
        cache_voice_key = chosen_voice or "default"
        if use_cache:
            cached_bytes = self.cache.get(chosen_prov_name, cache_voice_key, clean_text, content_type)
            if cached_bytes:
                return TTSResult(
                    audio_bytes=cached_bytes,
                    content_type=content_type,
                    provider=chosen_prov_name,
                    voice_id=cache_voice_key,
                    cached=True,
                    fallback_used=False,
                )

        # Спроба синтезу через основний провайдер
        primary_error: Exception | None = None
        if primary_provider and primary_provider.is_configured():
            try:
                res = primary_provider.synthesize(clean_text, voice_id=chosen_voice, **kwargs)
                if use_cache and res.audio_bytes:
                    put_voice = cache_voice_key if cache_voice_key != "default" else (res.voice_id or "default")
                    self.cache.put(chosen_prov_name, put_voice, clean_text, res.audio_bytes, res.content_type)
                return res
            except Exception as e:
                primary_error = e
                logger.warning(
                    f"Основний TTS провайдер '{chosen_prov_name}' зазнав помилки ({type(e).__name__}: {e}). "
                    f"Запускаємо резервний fallback на '{self.fallback_provider_name}'."
                )
        else:
            primary_error = TTSAuthError(f"Провайдер '{chosen_prov_name}' не сконфігурований (відсутній API-ключ)")
            logger.info(f"Провайдер '{chosen_prov_name}' не налаштований. Використовуємо fallback '{self.fallback_provider_name}'.")

        # Fallback на резервний провайдер
        eff_fb_name = self.effective_fallback_provider_name
        fallback_prov = self.get_provider(eff_fb_name) if eff_fb_name else None
        if fallback_prov and fallback_prov.name != chosen_prov_name and fallback_prov.is_configured():
            try:
                fb_voice = "uk-UA-PolinaNeural" if fallback_prov.name == "edge" else None
                res = fallback_prov.synthesize(clean_text, voice_id=fb_voice, **kwargs)
                res.fallback_used = True
                res.fallback_reason = str(primary_error)
                if use_cache and res.audio_bytes:
                    self.cache.put(fallback_prov.name, res.voice_id, clean_text, res.audio_bytes, res.content_type)
                return res
            except Exception as fb_err:
                logger.error(f"Резервний TTS провайдер '{eff_fb_name}' також зазнав помилки: {fb_err}")
                raise TTSError(
                    f"Синтез мовлення не вдався. Основний: {primary_error}; Резервний: {fb_err}",
                    browser_fallback_recommended=True,
                )

        # Якщо серверний fallback недоступний або не спрацював — рекомендуємо браузерний fallback
        raise TTSError(
            f"Помилка синтезу мовлення: {primary_error}",
            browser_fallback_recommended=True,
        )

    def speak_locally(
        self,
        text: str,
        voice_id: str | None = None,
        wait: bool = False,
        on_complete: Any = None,
    ) -> bool:
        """Синтезує та відтворює звук на хостовому PipeWire / Bluetooth аудіовиході.

        При wait=True блокує потік до реального завершення процесу програвача і повертає True лише при returncode == 0.
        При wait=False запускає відтворення у фоновому потоці та повертає True, якщо потік запущено.
        """
        if not text or not text.strip():
            if on_complete:
                try:
                    on_complete(False)
                except Exception:
                    pass
            return False

        def _play_sync() -> bool:
            success = False
            try:
                res = self.synthesize(text, voice_id=voice_id)
                if res and res.audio_bytes:
                    self.cache.cache_dir.mkdir(parents=True, exist_ok=True)
                    ext = ".wav" if "wav" in res.content_type else ".mp3"
                    tmp_file = self.cache.cache_dir / f"local_playback{ext}"
                    tmp_file.write_bytes(res.audio_bytes)

                    for cmd in (
                        ["pw-play", str(tmp_file)],
                        ["gst-play-1.0", "--no-interactive", str(tmp_file)],
                    ):
                        try:
                            proc = subprocess.run(cmd, capture_output=True, timeout=20)
                            if proc.returncode == 0:
                                success = True
                                return True
                        except FileNotFoundError:
                            continue
            except Exception as e:
                logger.warning(f"Помилка локального відтворення TTS: {e}")

            # Аварійний резерв spd-say
            try:
                clean = normalize_ukrainian_text(text, max_length=self.max_text_length)
                if clean:
                    proc = subprocess.run(["spd-say", "-l", "uk", "-r", "0", clean], capture_output=True, timeout=15)
                    if proc.returncode == 0:
                        success = True
                        return True
            except Exception as ex:
                logger.error(f"Fallback spd-say зазнав невдачі: {ex}")
            return False

        def _worker():
            ok = False
            try:
                ok = _play_sync()
            finally:
                if on_complete:
                    try:
                        on_complete(ok)
                    except Exception:
                        pass

        if wait:
            ok = _play_sync()
            if on_complete:
                try:
                    on_complete(ok)
                except Exception:
                    pass
            return ok

        threading.Thread(target=_worker, daemon=True).start()
        return True


# Глобальний екземпляр TTSManager
tts_manager = TTSManager()
