"""Клієнт OpenRouter з підтримкою виклику інструментів (tools), обмежень витрат,
політики конфіденційності, таймаутів, повторних спроб (backoff) та обліку токенів.
"""
import contextlib
import fcntl
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from server.config import config

logger = logging.getLogger(__name__)

# Тарифи на моделі (USD за 1M токенів) є приблизними орієнтирами для консервативного лімітування бюджету.
PRICING_IS_APPROXIMATE = True
PRICING_SAFETY_MULTIPLIER = 1.25

# Таблиця цін OpenRouter на моделі (USD за 1M токенів)
MODEL_PRICING: dict[str, dict[str, float]] = {
    # Baseline
    "google/gemini-3-flash-preview": {"prompt": 0.50, "completion": 3.00},
    "google/gemini-2.5-flash": {"prompt": 0.30, "completion": 2.50},
    # Швидший та дешевший кандидат
    "google/gemini-2.5-flash-lite": {"prompt": 0.10, "completion": 0.40},
    # Високоточний кандидат для Function Calling
    "openai/gpt-4o-mini": {"prompt": 0.15, "completion": 0.60},
    "openai/gpt-4o-mini-2024-07-18": {"prompt": 0.15, "completion": 0.60},
    # Модель з відкритими вагами
    "meta-llama/llama-3.3-70b-instruct": {"prompt": 0.20, "completion": 0.52},
    # Важковаговик / флагман
    "google/gemini-2.5-pro": {"prompt": 1.25, "completion": 10.00},
    "google/gemini-2.5-pro-preview": {"prompt": 1.25, "completion": 10.00},
    # Інші актуальні моделі
    "deepseek/deepseek-chat": {"prompt": 0.26, "completion": 1.03},
    "qwen/qwen-2.5-72b-instruct": {"prompt": 0.36, "completion": 0.40},
    # За замовчуванням
    "default": {"prompt": 0.30, "completion": 2.50}
}


class OpenRouterError(Exception):
    """Базовий клас помилок OpenRouter."""
    pass


class OpenRouterAuthError(OpenRouterError):
    """Помилка авторизації (401/403)."""
    pass


class OpenRouterRateLimitError(OpenRouterError):
    """Перевищення ліміту частоти запитів (429)."""
    pass


class OpenRouterServerError(OpenRouterError):
    """Помилка серверів OpenRouter (5xx)."""
    pass


class OpenRouterTimeoutError(OpenRouterError):
    """Вичерпано час очікування відповіді (Timeout)."""
    pass


class OpenRouterPrivacyError(OpenRouterError):
    """Запит відхилено провайдером через обмеження data_collection."""
    pass


class OpenRouterBudgetExceededError(OpenRouterError):
    """Перевищено встановлений ліміт щоденних витрат."""
    pass


class OpenRouterConnectionError(OpenRouterError):
    """Помилка мережевого з'єднання з API."""
    pass


_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_LOCAL_IPV4_RE = re.compile(
    r"\b(?:"
    r"192\.168\.\d{1,3}\.\d{1,3}"
    r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r"|127\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|169\.254\.\d{1,3}\.\d{1,3}"
    r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
    r")\b"
)
_LOCAL_IPV6_RE = re.compile(
    r"(?i)\b(?:fe80:(?:[0-9a-f]{0,4}:){1,7}[0-9a-f]{0,4}|fd7a:115c:a1e0:[0-9a-f:]*)(?:%[a-z0-9_.-]+)?"
)
_OPENROUTER_KEY_RE = re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{8,}\b")
_BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_.\-]{6,}")
_TELEGRAM_TOKEN_RE = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b")
_KV_SECRET_RE = re.compile(
    r"(?i)(?:\b[a-z0-9_]*(?:key|token|secret|password|passwd|pin|pwd)['\"]?\s*[:=]\s*['\"]?)([^\s'\",;}{]{4,})(['\"]?)"
)
_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+\b")
_PHONE_UA_RE = re.compile(r"\+380(?:[\s\-()]*\d){9}\b")
_SECRET_ENV_MARKERS = ("KEY", "TOKEN", "SECRET", "PASS", "PIN", "AUTH", "CREDENTIAL")


def _get_env_secrets() -> list[str]:
    """Повертає непорожні значення секретних змінних середовища (довжиною >= 4)."""
    secrets_list: list[str] = []
    for k, v in os.environ.items():
        ku = k.upper()
        if ku == "PWD" or not v or len(v) < 4:
            continue
        if any(marker in ku for marker in _SECRET_ENV_MARKERS):
            secrets_list.append(v)
    secrets_list.sort(key=len, reverse=True)
    return secrets_list


def sanitize_outbound_text(text: str) -> str:
    """Редагує чутливі дані (MAC, локальні IP, секрети, email, телефони) у рядку перед відправкою назовні."""
    if not text or not isinstance(text, str):
        return "" if text is None else str(text)

    res = text
    for secret_val in _get_env_secrets():
        if secret_val in res:
            res = res.replace(secret_val, "[REDACTED]")

    res = _MAC_RE.sub("[MAC]", res)
    res = _LOCAL_IPV4_RE.sub("[LAN]", res)
    res = _LOCAL_IPV6_RE.sub("[LAN]", res)
    res = _OPENROUTER_KEY_RE.sub("[REDACTED]", res)
    res = _BEARER_TOKEN_RE.sub("[REDACTED]", res)
    res = _TELEGRAM_TOKEN_RE.sub("[REDACTED]", res)
    res = _KV_SECRET_RE.sub(r"[REDACTED]", res)
    res = _EMAIL_RE.sub("[PRIVATE]", res)
    res = _PHONE_UA_RE.sub("[PRIVATE]", res)
    return res


def sanitize_outbound_payload(obj: Any) -> Any:
    """Рекурсивно санітизує весь вихідний JSON payload (dict, list, str)."""
    if isinstance(obj, str):
        return sanitize_outbound_text(obj)
    if isinstance(obj, list):
        return [sanitize_outbound_payload(item) for item in obj]
    if isinstance(obj, dict):
        return {k: sanitize_outbound_payload(v) for k, v in obj.items()}
    return obj


def sanitize_context_snapshot(snapshot: str) -> str:
    """Видаляє чутливі локальні IP-адреси, MAC-адреси та паролі з контексту телеметрії перед надсиланням у LLM."""
    if not snapshot or not isinstance(snapshot, str):
        return ""
    return sanitize_outbound_text(snapshot)


class CostTracker:
    """Облік використання токенів та витрат (USD) у розрізі днів із захистом від перевищення бюджету."""

    PRICING_IS_APPROXIMATE = PRICING_IS_APPROXIMATE
    PRICING_SAFETY_MULTIPLIER = PRICING_SAFETY_MULTIPLIER
    _REGISTRY_GUARD = threading.Lock()
    _PATH_LOCKS: dict[str, threading.Lock] = {}
    _IN_FLIGHT_BY_PATH: dict[str, float] = {}

    @property
    def storage_path(self) -> Path:
        if getattr(self, "_custom_storage_path", None):
            return self._custom_storage_path
        from server.utils.paths import get_memory_dir
        return get_memory_dir() / "openrouter_usage.json"

    @storage_path.setter
    def storage_path(self, val):
        self._custom_storage_path = Path(val) if val else None

    def __init__(self, storage_path: Path | None = None):
        self._custom_storage_path = Path(storage_path) if storage_path is not None else None
        self._lock = threading.Lock()
        with self._locked_storage():
            self._load()

    def _path_key(self) -> str:
        try:
            return str(self.storage_path.resolve())
        except Exception:
            return str(self.storage_path)

    def _get_path_lock(self) -> threading.Lock:
        key = self._path_key()
        with self._REGISTRY_GUARD:
            if key not in self._PATH_LOCKS:
                self._PATH_LOCKS[key] = threading.Lock()
            return self._PATH_LOCKS[key]

    @contextlib.contextmanager
    def _locked_storage(self):
        path_lock = self._get_path_lock()
        with self._lock, path_lock:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path = self.storage_path.with_suffix(".lock")
            with open(lock_path, "a+", encoding="utf-8") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    def _today_key(self) -> str:
        return time.strftime("%Y-%m-%d")

    def _load(self):
        self._data: dict[str, Any] = {}
        if self.storage_path.exists():
            try:
                content = self.storage_path.read_text(encoding="utf-8").strip()
                if content:
                    self._data = json.loads(content)
            except Exception as e:
                logger.warning(f"Не вдалося завантажити історію витрат: {e}")

    def _save(self):
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.storage_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.storage_path)
        except Exception as e:
            logger.debug(f"Помилка збереження історії витрат: {e}")

    def estimate_conservative_cost(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        fallback_model: str | None = None,
    ) -> float:
        """Консервативно оцінює максимальну вартість запиту (prompt + max_tokens * 1.25 за найдорожчим тарифом)."""
        try:
            serialized = json.dumps(
                {"messages": messages, "tools": tools or []},
                ensure_ascii=False,
                default=str,
            )
        except Exception:
            serialized = str(messages)

        est_prompt_tokens = max(1, len(serialized) // 3 + 50)
        est_completion_tokens = max(0, int(max_tokens or 0))

        primary_pricing = MODEL_PRICING.get(model, MODEL_PRICING["default"])
        prompt_rate = primary_pricing["prompt"]
        completion_rate = primary_pricing["completion"]

        if fallback_model:
            fb_pricing = MODEL_PRICING.get(fallback_model, MODEL_PRICING["default"])
            prompt_rate = max(prompt_rate, fb_pricing["prompt"])
            completion_rate = max(completion_rate, fb_pricing["completion"])

        raw_cost = (
            (est_prompt_tokens / 1_000_000.0) * prompt_rate
            + (est_completion_tokens / 1_000_000.0) * completion_rate
        ) * self.PRICING_SAFETY_MULTIPLIER
        return max(0.000001, round(raw_cost, 6)) if raw_cost > 0 else 0.0

    def reserve_budget(self, daily_budget_usd: float, estimated_cost_usd: float = 0.005) -> tuple[bool, float]:
        """
        Atomically checks budget and reserves estimated cost before sending request.
        Returns (success, reserved_amount).
        """
        if daily_budget_usd <= 0:
            return True, 0.0

        est = max(0.0, float(estimated_cost_usd))
        key = self._path_key()
        with self._locked_storage():
            self._load()
            today = self._today_key()
            if today not in self._data:
                self._data[today] = {
                    "requests": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "total_cost_usd": 0.0,
                    "reserved_usd": 0.0,
                }
            rec = self._data[today]
            spent = float(rec.get("total_cost_usd", 0.0))
            disk_reserved = float(rec.get("reserved_usd", 0.0))
            in_flight = float(self._IN_FLIGHT_BY_PATH.get(key, 0.0))
            effective_reserved = max(disk_reserved, in_flight)

            if (spent + effective_reserved + est) > daily_budget_usd + 1e-9:
                return False, 0.0

            new_reserved = round(effective_reserved + est, 6)
            rec["reserved_usd"] = new_reserved
            self._IN_FLIGHT_BY_PATH[key] = new_reserved
            self._save()
            return True, est

    def release_reservation(self, reserved_amount_usd: float):
        """Releases unspent reservation on error or cancellation."""
        if reserved_amount_usd <= 0:
            return
        key = self._path_key()
        with self._locked_storage():
            self._load()
            today = self._today_key()
            if today in self._data:
                rec = self._data[today]
                cur_res = float(rec.get("reserved_usd", 0.0))
                new_res = max(0.0, round(cur_res - reserved_amount_usd, 6))
                rec["reserved_usd"] = new_res
                self._IN_FLIGHT_BY_PATH[key] = new_res
                self._save()
            else:
                cur_inf = float(self._IN_FLIGHT_BY_PATH.get(key, 0.0))
                self._IN_FLIGHT_BY_PATH[key] = max(0.0, round(cur_inf - reserved_amount_usd, 6))

    def commit_usage(self, model: str, prompt_tokens: int, completion_tokens: int, reserved_amount_usd: float = 0.0) -> float:
        """
        Commits actual usage, adjusts reserved budget, and returns cost in USD.
        """
        pricing = MODEL_PRICING.get(model, MODEL_PRICING["default"])
        p_cost = (prompt_tokens / 1_000_000.0) * pricing["prompt"]
        c_cost = (completion_tokens / 1_000_000.0) * pricing["completion"]
        req_cost = round(p_cost + c_cost, 6)

        key = self._path_key()
        with self._locked_storage():
            self._load()
            today = self._today_key()
            if today not in self._data:
                self._data[today] = {
                    "requests": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "total_cost_usd": 0.0,
                    "reserved_usd": 0.0,
                }
            rec = self._data[today]
            rec["requests"] = int(rec.get("requests", 0)) + 1
            rec["prompt_tokens"] = int(rec.get("prompt_tokens", 0)) + prompt_tokens
            rec["completion_tokens"] = int(rec.get("completion_tokens", 0)) + completion_tokens
            rec["total_tokens"] = int(rec.get("total_tokens", 0)) + (prompt_tokens + completion_tokens)
            rec["total_cost_usd"] = round(float(rec.get("total_cost_usd", 0.0)) + req_cost, 6)
            if reserved_amount_usd > 0:
                cur_res = float(rec.get("reserved_usd", 0.0))
                new_res = max(0.0, round(cur_res - reserved_amount_usd, 6))
                rec["reserved_usd"] = new_res
                self._IN_FLIGHT_BY_PATH[key] = new_res
            self._save()
            return req_cost

    def add_usage(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        """Розраховує вартість запиту, додає до денного обліку та повертає вартість у USD (аліас до commit_usage)."""
        return self.commit_usage(model, prompt_tokens, completion_tokens, reserved_amount_usd=0.0)

    def is_budget_exceeded(self, daily_budget_usd: float) -> bool:
        """Перевіряє, чи не перевищено денний ліміт витрат."""
        if daily_budget_usd <= 0:
            return False
        with self._locked_storage():
            self._load()
            today = self._today_key()
            spent = float(self._data.get(today, {}).get("total_cost_usd", 0.0))
            reserved = float(self._data.get(today, {}).get("reserved_usd", 0.0))
            return (spent + reserved) >= daily_budget_usd

    def get_today_cost(self) -> float:
        today = self._today_key()
        with self._locked_storage():
            self._load()
            return float(self._data.get(today, {}).get("total_cost_usd", 0.0))

    def get_today_stats(self) -> dict[str, Any]:
        today = self._today_key()
        with self._locked_storage():
            self._load()
            stats = dict(self._data.get(today, {
                "requests": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "total_cost_usd": 0.0,
                "reserved_usd": 0.0,
            }))
            stats["pricing_approximate"] = True
            return stats


class OpenRouterClient:
    """Надійний клієнт OpenRouter із захистом конфіденційності, таймаутами та повторними спробами."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        api_base: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        retry_backoff: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        daily_budget_usd: float | None = None,
        provider_preferences: dict[str, Any] | None = None,
        cost_tracker: CostTracker | None = None
    ):
        llm_cfg = config.get("llm", {}) if isinstance(config, dict) else {}

        # 1. API-ключ (ніколи не зберігається в YAML чи клієнті)
        self.api_key = (
            api_key
            or os.getenv("OPENROUTER_API_KEY")
            or os.getenv("LLM_API_KEY")
            or llm_cfg.get("api_key")
            or ""
        ).strip()

        # 2. Модель: за замовчуванням baseline google/gemini-3-flash-preview
        self.model = (
            model
            or os.getenv("OPENROUTER_MODEL")
            or llm_cfg.get("model")
            or "google/gemini-3-flash-preview"
        ).strip().replace("openrouter/", "")

        # 2.1 Резервна модель (fallback): за замовчуванням openai/gpt-4o-mini
        self.fallback_model = (
            llm_cfg.get("fallback_model")
            or os.getenv("OPENROUTER_FALLBACK_MODEL")
            or "openai/gpt-4o-mini"
        ).strip().replace("openrouter/", "")

        # 3. Базовий URL
        self.api_base = (
            api_base
            or llm_cfg.get("api_base")
            or "https://openrouter.ai/api/v1"
        ).rstrip("/")

        # 4. Мережеві параметри та повторні спроби
        self.timeout = float(timeout if timeout is not None else (os.getenv("OPENROUTER_TIMEOUT") or llm_cfg.get("timeout", 8.0)))
        self.max_retries = int(max_retries if max_retries is not None else (os.getenv("OPENROUTER_MAX_RETRIES") or llm_cfg.get("max_retries", 2)))
        self.retry_backoff = float(retry_backoff if retry_backoff is not None else llm_cfg.get("retry_backoff", 1.0))
        self.max_tokens = int(max_tokens if max_tokens is not None else (os.getenv("OPENROUTER_MAX_TOKENS") or llm_cfg.get("max_tokens", 400)))
        self.temperature = float(temperature if temperature is not None else llm_cfg.get("temperature", 0.95))

        # 5. Обмеження витрат
        self.daily_budget_usd = float(
            daily_budget_usd
            if daily_budget_usd is not None
            else os.getenv("OPENROUTER_DAILY_BUDGET")
            or llm_cfg.get("daily_budget_usd", 1.00)
        )

        # 6. Політика конфіденційності провайдера
        cfg_pref = llm_cfg.get("provider_preferences", {})
        env_data_col = os.getenv("OPENROUTER_DATA_COLLECTION")
        default_pref = {"data_collection": "deny", "allow_fallbacks": True}
        if isinstance(cfg_pref, dict):
            default_pref.update(cfg_pref)
        if env_data_col:
            default_pref["data_collection"] = env_data_col.strip()
        self.provider_preferences = provider_preferences or default_pref

        # 7. Трекер витрат
        self.cost_tracker = cost_tracker or CostTracker()

    def has_api_key(self) -> bool:
        return bool(self.api_key)

    def _send_single_model_completion(
        self,
        target_model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        timeout: float | None = None,
        reserved_amount: float = 0.0
    ) -> dict[str, Any]:
        req_id = f"gen_{uuid.uuid4().hex[:10]}"
        req_timeout = timeout or self.timeout

        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "provider": self.provider_preferences
        }

        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        # Повна рекурсивна санітизація всього остаточного outbound JSON payload перед HTTP-запитом
        payload = sanitize_outbound_payload(payload)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://smartgarage.local",
            "X-Title": "SmartGarage-AI",
            "X-Request-ID": req_id
        }

        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            t0 = time.time()
            try:
                resp = requests.post(
                    f"{self.api_base}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=req_timeout
                )
                latency_ms = int((time.time() - t0) * 1000)

                # 1. Успіх
                if resp.status_code == 200:
                    data = resp.json()
                    usage = data.get("usage", {})
                    p_tok = int(usage.get("prompt_tokens", 0))
                    c_tok = int(usage.get("completion_tokens", 0))
                    cost = self.cost_tracker.commit_usage(target_model, p_tok, c_tok, reserved_amount_usd=reserved_amount)

                    # Структурований лог без витоку промпту чи ключів
                    logger.info(
                        f"[OpenRouter] req_id={req_id} model={target_model} status=200 "
                        f"latency={latency_ms}ms prompt_tokens={p_tok} completion_tokens={c_tok} "
                        f"cost_usd=${cost:.6f}"
                    )
                    return data

                # 2. Rate limit (429)
                if resp.status_code == 429:
                    logger.warning(
                        f"[OpenRouter] req_id={req_id} model={target_model} status=429 (RateLimit) "
                        f"attempt={attempt + 1}/{self.max_retries + 1} latency={latency_ms}ms"
                    )
                    if attempt < self.max_retries:
                        retry_after = resp.headers.get("Retry-After")
                        wait_sec = self.retry_backoff * (2 ** attempt)
                        if retry_after:
                            try:
                                wait_sec = min(float(retry_after), 5.0)
                            except ValueError:
                                pass
                        time.sleep(wait_sec)
                        continue
                    raise OpenRouterRateLimitError(
                        "⚠️ Перевищено ліміт частоти запитів до OpenRouter (Rate Limit / 429). "
                        "Будь ласка, зачекайте декілька секунд."
                    )

                # 3. Серверні помилки (500, 502, 503, 504)
                if resp.status_code in (500, 502, 503, 504):
                    logger.warning(
                        f"[OpenRouter] req_id={req_id} model={target_model} status={resp.status_code} "
                        f"attempt={attempt + 1}/{self.max_retries + 1} latency={latency_ms}ms"
                    )
                    if attempt < self.max_retries:
                        time.sleep(self.retry_backoff * (2 ** attempt))
                        continue
                    raise OpenRouterServerError(
                        f"⚠️ Сервіс OpenRouter тимчасово недоступний (помилка сервера {resp.status_code}). "
                        "Спробуйте пізніше."
                    )

                # 4. Помилки авторизації (401, 403)
                if resp.status_code in (401, 403):
                    logger.error(f"[OpenRouter] req_id={req_id} model={target_model} status={resp.status_code} (AuthError)")
                    raise OpenRouterAuthError(
                        "⚠️ Помилка авторизації в OpenRouter: недійсний або заблокований API-ключ у .env."
                    )

                # 5. Помилка обмеження конфіденційності (data_collection: deny)
                resp_text = resp.text
                if resp.status_code in (400, 404) and any(k in resp_text.lower() for k in ("data_collection", "privacy", "provider requirements", "no available provider")):
                    logger.warning(f"[OpenRouter] req_id={req_id} PrivacyRequirementRejected: {resp_text[:120]}")
                    raise OpenRouterPrivacyError(
                        "⚠️ Провайдер відхилив запит через обмеження конфіденційності (data_collection: deny). "
                        "Моделі, що вимагають збереження даних, заблоковані."
                    )

                # 6. Інші помилки API
                err_msg = ""
                try:
                    err_msg = resp.json().get("error", {}).get("message", "")
                except Exception:
                    pass
                if not err_msg:
                    err_msg = resp_text[:120]

                logger.error(f"[OpenRouter] req_id={req_id} status={resp.status_code} error={err_msg}")
                raise OpenRouterError(f"⚠️ Помилка OpenRouter API ({resp.status_code}): {err_msg}")

            except requests.exceptions.Timeout:
                latency_ms = int((time.time() - t0) * 1000)
                logger.warning(
                    f"[OpenRouter] req_id={req_id} model={target_model} Timeout "
                    f"attempt={attempt + 1}/{self.max_retries + 1} latency={latency_ms}ms"
                )
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff)
                    continue
                raise OpenRouterTimeoutError(
                    "⚠️ Час очікування відповіді від OpenRouter вичерпано (Timeout). Перевірте інтернет або повторіть запит."
                )

            except (OpenRouterError, OpenRouterRateLimitError, OpenRouterServerError, OpenRouterAuthError, OpenRouterPrivacyError, OpenRouterBudgetExceededError):
                raise

            except requests.exceptions.RequestException as re_err:
                logger.warning(f"[OpenRouter] req_id={req_id} NetworkException: {re_err}")
                last_error = re_err
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff)
                    continue

        if last_error:
            raise OpenRouterConnectionError(f"⚠️ Тимчасова помилка зв'язку з сервером OpenRouter: {last_error}")

        raise OpenRouterError("⚠️ Не вдалося отримати відповідь від OpenRouter.")

    def send_chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        timeout: float | None = None,
        model: str | None = None
    ) -> dict[str, Any]:
        """Надсилає запит chat/completions з автоматичним retry/backoff для 429/5xx,
        резервною моделлю (fallback), контролем конфіденційності та безпечним structured logging.
        """
        if not self.has_api_key():
            raise OpenRouterAuthError("Відсутній ключ авторизації OPENROUTER_API_KEY у .env.")

        target_model = model or self.model
        safe_messages = sanitize_outbound_payload(messages)
        safe_tools = sanitize_outbound_payload(tools) if tools else None
        est_cost = self.cost_tracker.estimate_conservative_cost(
            model=target_model,
            messages=safe_messages,
            max_tokens=self.max_tokens,
            tools=safe_tools,
            fallback_model=self.fallback_model,
        )

        # Атомарне попереднє резервування бюджету перед виконанням запиту
        reserved_ok, reserved_amount = self.cost_tracker.reserve_budget(
            daily_budget_usd=self.daily_budget_usd,
            estimated_cost_usd=est_cost
        )
        if not reserved_ok:
            spent = self.cost_tracker.get_today_cost()
            raise OpenRouterBudgetExceededError(
                f"⚠️ Досягнуто денного ліміту витрат на AI (${self.daily_budget_usd:.2f} USD, витрачено ${spent:.4f}). "
                "Запити тимчасово призупинено для захисту балансу."
            )

        try:
            return self._send_single_model_completion(
                target_model, safe_messages, safe_tools, tool_choice, timeout, reserved_amount=reserved_amount
            )
        except (
            OpenRouterRateLimitError,
            OpenRouterServerError,
            OpenRouterTimeoutError,
            OpenRouterConnectionError,
        ) as err:
            if target_model != self.fallback_model and self.fallback_model:
                logger.warning(
                    f"[OpenRouter] Primary model '{target_model}' failed ({err}). "
                    f"Attempting fallback to '{self.fallback_model}'..."
                )
                try:
                    return self._send_single_model_completion(
                        self.fallback_model, safe_messages, safe_tools, tool_choice, timeout, reserved_amount=reserved_amount
                    )
                except Exception as fb_err:
                    self.cost_tracker.release_reservation(reserved_amount)
                    logger.error(f"[OpenRouter] Fallback model '{self.fallback_model}' also failed: {fb_err}")
                    raise err
            self.cost_tracker.release_reservation(reserved_amount)
            raise
        except Exception:
            self.cost_tracker.release_reservation(reserved_amount)
            raise

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        timeout: float | None = None,
        model: str | None = None
    ) -> dict[str, Any]:
        """Аліас для send_chat_completion()."""
        return self.send_chat_completion(
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            timeout=timeout,
            model=model,
        )


# Глобальний екземпляр
openrouter_client = OpenRouterClient()
