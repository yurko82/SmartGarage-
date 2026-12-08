"""
server/voice/synthesizer.py — Синтез мовлення (Text-to-Speech)
Обгортка над server/tts/manager.py для озвучення відповідей асистента українською мовою.
"""

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("VoiceListener.Synthesizer")


class VoiceSynthesizer:
    """Синтезатор мовлення для голосового асистента."""

    def __init__(self, tts_manager=None):
        self._manager = tts_manager

    @property
    def manager(self):
        if self._manager is None:
            try:
                from server.tts.manager import tts_manager

                self._manager = tts_manager
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати TTSManager: {e}")
        return self._manager

    def synthesize(self, text: str, provider: str | None = "edge") -> bytes | None:
        """Синтезувати текст у байти MP3."""
        if not self.manager or not text.strip():
            return None
        try:
            result = self.manager.synthesize(text, provider=provider)
            if result and hasattr(result, "audio_bytes"):
                return result.audio_bytes
        except Exception as e:
            logger.error(f"Помилка синтезу мовлення: {e}")
        return None

    def speak(self, text: str, provider: str | None = None) -> bool:
        """Синхронно синтезувати та відтворити відповідь через PipeWire / GStreamer."""
        if not text or not text.strip() or not self.manager:
            return False

        audio = self.synthesize(text, provider=provider)
        if audio:
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(prefix="sg_voice_", suffix=".mp3", delete=False) as tf:
                    tf.write(audio)
                    tmp_path = Path(tf.name)

                for cmd in (
                    ["pw-play", str(tmp_path)],
                    ["gst-play-1.0", "--no-interactive", str(tmp_path)],
                ):
                    try:
                        proc = subprocess.run(cmd, capture_output=True, timeout=20)
                        if proc.returncode == 0:
                            return True
                    except FileNotFoundError:
                        continue
            except Exception as e:
                logger.warning(f"Помилка локального відтворення TTS: {e}")
            finally:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)

        if hasattr(self.manager, "speak_locally"):
            try:
                self.manager.speak_locally(text)
                return True
            except Exception as e:
                logger.error(f"Помилка fallback speak_locally: {e}")
        return False

    def synthesize_to_file(self, text: str, output_path: str, provider: str | None = "edge") -> bool:
        """Синтезувати та зберегти аудіофайл."""
        audio = self.synthesize(text, provider=provider)
        if not audio:
            return False
        try:
            with open(output_path, "wb") as f:
                f.write(audio)
            return True
        except Exception as e:
            logger.error(f"Помилка запису файлу {output_path}: {e}")
            return False
