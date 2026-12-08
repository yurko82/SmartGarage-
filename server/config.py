import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.parent
load_dotenv(BASE_DIR / ".env", override=True)

CONFIG_PATH = BASE_DIR / "config" / "config.yaml"


def _apply_env_overrides(cfg: dict[str, Any]) -> dict[str, Any]:
    """Apply environment variable overrides onto loaded YAML config."""
    if "llm" in cfg and isinstance(cfg["llm"], dict):
        env_llm_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("LLM_API_KEY")
        if env_llm_key:
            cfg["llm"]["api_key"] = env_llm_key.strip()

        env_model = os.getenv("OPENROUTER_MODEL")
        if env_model:
            cfg["llm"]["model"] = env_model.strip()

        env_timeout = os.getenv("OPENROUTER_TIMEOUT")
        if env_timeout:
            try:
                cfg["llm"]["timeout"] = float(env_timeout)
            except ValueError:
                pass

        env_max_tokens = os.getenv("OPENROUTER_MAX_TOKENS")
        if env_max_tokens:
            try:
                cfg["llm"]["max_tokens"] = int(env_max_tokens)
            except ValueError:
                pass

        env_daily_budget = os.getenv("OPENROUTER_DAILY_BUDGET") or os.getenv("OPENROUTER_MAX_DAILY_COST")
        if env_daily_budget:
            try:
                cfg["llm"]["daily_budget_usd"] = float(env_daily_budget)
            except ValueError:
                pass

        env_data_col = os.getenv("OPENROUTER_DATA_COLLECTION")
        if env_data_col:
            if "provider_preferences" not in cfg["llm"] or not isinstance(cfg["llm"]["provider_preferences"], dict):
                cfg["llm"]["provider_preferences"] = {}
            cfg["llm"]["provider_preferences"]["data_collection"] = env_data_col.strip()

    # Telegram overrides
    if "telegram" not in cfg or not isinstance(cfg["telegram"], dict):
        cfg["telegram"] = {}
    env_tg_token = os.getenv("TELEGRAM_BOT_TOKEN")
    if env_tg_token:
        cfg["telegram"]["bot_token"] = env_tg_token.strip()
    env_tg_chat_id = os.getenv("TELEGRAM_ADMIN_CHAT_ID")
    if env_tg_chat_id and env_tg_chat_id.strip():
        raw_chat_id = env_tg_chat_id.strip()
        try:
            cfg["telegram"]["admin_chat_id"] = int(raw_chat_id)
        except ValueError:
            cfg["telegram"]["admin_chat_id"] = raw_chat_id

    # Server overrides
    if "server" not in cfg or not isinstance(cfg["server"], dict):
        cfg["server"] = {}
    env_server_port = os.getenv("SERVER_PORT")
    if env_server_port and env_server_port.strip():
        try:
            cfg["server"]["port"] = int(env_server_port.strip())
        except ValueError:
            pass

    # MQTT overrides
    if "mqtt" not in cfg or not isinstance(cfg["mqtt"], dict):
        cfg["mqtt"] = {}
    env_mqtt_user = os.getenv("MQTT_USER")
    if env_mqtt_user and env_mqtt_user.strip():
        cfg["mqtt"]["username"] = env_mqtt_user.strip()
    env_mqtt_password = os.getenv("MQTT_PASSWORD")
    if env_mqtt_password:
        cfg["mqtt"]["password"] = env_mqtt_password

    # ESP32 & Projector LAN overrides
    if "esp32" not in cfg or not isinstance(cfg["esp32"], dict):
        cfg["esp32"] = {}
    env_esp32_host = os.getenv("ESP32_HOST")
    if env_esp32_host and env_esp32_host.strip():
        cfg["esp32"]["host"] = env_esp32_host.strip()

    if "projector" not in cfg or not isinstance(cfg["projector"], dict):
        cfg["projector"] = {}
    env_proj_ip = os.getenv("PROJECTOR_IP")
    if env_proj_ip and env_proj_ip.strip():
        cfg["projector"]["ip"] = env_proj_ip.strip()
    env_proj_uuid = os.getenv("PROJECTOR_DLNA_UUID")
    if env_proj_uuid and env_proj_uuid.strip():
        cfg["projector"]["dlna_uuid"] = env_proj_uuid.strip()

    # TTS Configuration & Environment Overrides
    if "tts" not in cfg or not isinstance(cfg["tts"], dict):
        cfg["tts"] = {}

    env_tts_provider = os.getenv("TTS_PROVIDER")
    if env_tts_provider:
        cfg["tts"]["provider"] = env_tts_provider.strip().lower()

    env_tts_model = os.getenv("TTS_MODEL")
    if env_tts_model:
        cfg["tts"]["model"] = env_tts_model.strip()

    env_tts_voice_id = os.getenv("TTS_VOICE_ID")
    if env_tts_voice_id:
        cfg["tts"]["voice_id"] = env_tts_voice_id.strip()

    env_tts_timeout = os.getenv("TTS_TIMEOUT")
    if env_tts_timeout:
        try:
            cfg["tts"]["timeout_seconds"] = float(env_tts_timeout)
        except ValueError:
            pass

    env_tts_max_len = os.getenv("TTS_MAX_TEXT_LENGTH")
    if env_tts_max_len:
        try:
            cfg["tts"]["max_text_length"] = int(env_tts_max_len)
        except ValueError:
            pass

    env_tts_fallback = os.getenv("TTS_FALLBACK_PROVIDER")
    if env_tts_fallback:
        cfg["tts"]["fallback_provider"] = env_tts_fallback.strip().lower()

    env_tts_enabled = os.getenv("TTS_ENABLED")
    if env_tts_enabled is not None:
        cfg["tts"]["enabled"] = env_tts_enabled.strip().lower() in ("1", "true", "yes")

    return cfg


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or CONFIG_PATH
    with open(path, encoding="utf-8") as f:
        loaded: dict[str, Any] = yaml.safe_load(f) or {}
    return _apply_env_overrides(loaded)


config: dict[str, Any] = load_config()


def reload_config(config_path: Path | None = None) -> dict[str, Any]:
    """Reload YAML config and re-apply env overrides in-place on `config`."""
    fresh = load_config(config_path)
    config.clear()
    config.update(fresh)
    return config

