"""
server/utils/squad_board.py — Читання стану постійної бригади субботів SmartGarage
та ведення живої стрічки реплік у Гаражному Штабі (/squad).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from server.utils.paths import get_squad_board_dir

_BOARD_LOCK = threading.Lock()
_MAX_CONTRACTS = 12
_MAX_LIVE_EVENTS_RETURNED = 30
_MAX_LIVE_EVENTS_STORED = 100

SQUAD_BOT_SPECS: tuple[tuple[str, str], ...] = (
    (
        "sg-core",
        "Ядро, Автоматизація, Графіки телеметрії, Присутність, Пам'ять, Telegram/MQTT",
    ),
    (
        "sg-hardware",
        "Залізо, ESP32-S3, CC1101 433 МГц, Реле, Ворота, BLE-сенсори, Проектор",
    ),
    (
        "sg-voice-audio",
        "Голосовий асистент, ШІ-чат (OpenRouter/Gemini), Подвійне аудіо (JX-BT / JBL Clip 5), Анти-РУ фільтр",
    ),
    (
        "sg-web-ui",
        "Веб-сервер Flask, REST/SSE API, Авторизація та Клієнтський UI",
    ),
    (
        "sg-config-ops",
        "Конфігурації, Шляхи даних (SMARTGARAGE_DATA_DIR), Аудит-лог, Systemd, CI/DevOps",
    ),
    (
        "sg-qa-auditor",
        "Наскрізні E2E-тести, Герметичність даних та ВТК якості",
    ),
)

_CARD_FIELD_RE = re.compile(r"^-\s+\*\*(?P<label>[^*]+)\*\*:\s*(?P<value>.+?)\s*$")
_CONTRACT_HEADER_RE = re.compile(
    r"^###\s*\[(?P<timestamp>[^\]]+)\]\s*(?P<from_bot>.+?)\s*->\s*(?P<to_bots>[^|]+?)\s*\|\s*(?P<topic>.+?)\s*$"
)


def _strip_wrapping_backticks(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned.startswith("`") and cleaned.endswith("`"):
        return cleaned[1:-1].strip()
    return cleaned


def _clean_bot_tokens(value: str) -> str:
    return value.replace("`", "").strip()


def _normalize_status(raw_status: str) -> str:
    upper = raw_status.upper().strip()
    if any(token in upper for token in ("WORKING", "ACTIVE", "IN_PROGRESS", "RUNNING")):
        return "WORKING"
    if upper.startswith("DONE") or upper.startswith("COMPLETED"):
        return "DONE"
    if "IDLE" in upper:
        return "IDLE"
    if "DONE" in upper:
        return "DONE"
    return "IDLE"


def _default_bot_entry(bot_id: str, default_direction: str) -> dict[str, Any]:
    return {
        "id": bot_id,
        "direction": default_direction,
        "status": "IDLE",
        "raw_status": "IDLE (READY)",
        "last_updated": "—",
        "task": "Очікує призначення задачі від Головного Координатора.",
        "last_check": "Перевірок у поточній сесії ще не запускалося.",
        "note": "Готовий до синхронізації контрактів через штаб бригади.",
    }


def _parse_bot_card(card_path: Path, bot_id: str, default_direction: str) -> dict[str, Any]:
    entry = _default_bot_entry(bot_id, default_direction)
    if not card_path.is_file():
        return entry

    try:
        lines = card_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return entry

    for line in lines:
        match = _CARD_FIELD_RE.match(line.strip())
        if not match:
            continue
        label = match.group("label").strip().lower()
        raw_val = match.group("value").strip()

        if "напрямок" in label:
            entry["direction"] = _strip_wrapping_backticks(raw_val) or default_direction
        elif "статус" in label:
            cleaned_status = _strip_wrapping_backticks(raw_val)
            entry["raw_status"] = cleaned_status or "IDLE"
            entry["status"] = _normalize_status(entry["raw_status"])
        elif "останнє оновлення" in label:
            entry["last_updated"] = _strip_wrapping_backticks(raw_val) or "—"
        elif "завдання" in label:
            entry["task"] = _strip_wrapping_backticks(raw_val)
        elif "перевірка" in label:
            entry["last_check"] = _strip_wrapping_backticks(raw_val)
        elif "нотатка" in label:
            entry["note"] = _strip_wrapping_backticks(raw_val)

    return entry


def _parse_contracts_sync(sync_path: Path) -> list[dict[str, Any]]:
    if not sync_path.is_file():
        return []

    try:
        lines = sync_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        header_match = _CONTRACT_HEADER_RE.match(line)
        if header_match:
            if current is not None:
                entries.append(current)
            current = {
                "timestamp": header_match.group("timestamp").strip(),
                "from_bot": _clean_bot_tokens(header_match.group("from_bot")),
                "to_bots": _clean_bot_tokens(header_match.group("to_bots")),
                "topic": _strip_wrapping_backticks(header_match.group("topic")),
                "details": [],
            }
            continue

        if line.startswith("## ") or line == "---":
            if current is not None:
                entries.append(current)
                current = None
            continue

        if current is not None:
            bullet = re.sub(r"^[-*]\s+", "", line).strip()
            if bullet:
                current["details"].append(bullet)

    if current is not None:
        entries.append(current)

    latest = entries[-_MAX_CONTRACTS:]
    latest.reverse()
    return latest


def _normalize_live_event(payload: dict[str, Any]) -> dict[str, Any] | None:
    text = str(payload.get("text", "")).strip()
    if not text:
        return None

    raw_ts = payload.get("ts")
    try:
        ts_val = float(raw_ts) if raw_ts is not None else time.time()
    except (TypeError, ValueError):
        ts_val = time.time()

    time_str = str(payload.get("time", "")).strip()
    if not time_str:
        time_str = datetime.fromtimestamp(ts_val).strftime("%H:%M:%S")

    event_id = str(payload.get("id", "")).strip() or f"evt-{uuid.uuid4().hex[:10]}"
    from_bot = str(payload.get("from_bot", "")).strip() or "coordinator"
    to_bot = str(payload.get("to_bot", "")).strip() or "all"
    kind = str(payload.get("kind", "")).strip() or "debate"

    return {
        "id": event_id,
        "ts": round(ts_val, 3),
        "time": time_str,
        "from_bot": from_bot,
        "to_bot": to_bot,
        "kind": kind,
        "text": text,
    }


def _read_live_events(events_path: Path, limit: int = _MAX_LIVE_EVENTS_RETURNED) -> list[dict[str, Any]]:
    if not events_path.is_file():
        return []

    try:
        raw_lines = events_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    events: list[dict[str, Any]] = []
    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        normalized = _normalize_live_event(parsed)
        if normalized is not None:
            events.append(normalized)

    if limit > 0:
        return events[-limit:]
    return events


def append_squad_event(
    from_bot: str,
    to_bot: str,
    text: str,
    kind: str = "debate",
) -> dict[str, Any]:
    """
    Безпечно додає репліку/подію суббота у `<board_dir>/live_events.jsonl`
    та підрізає файл до останніх 100 записів.
    """
    cleaned_text = str(text).strip()
    if not cleaned_text:
        raise ValueError("Текст події штабу не може бути порожнім")

    now_ts = round(time.time(), 3)
    event: dict[str, Any] = {
        "id": f"evt-{int(now_ts * 1000)}-{uuid.uuid4().hex[:6]}",
        "ts": now_ts,
        "time": datetime.fromtimestamp(now_ts).strftime("%H:%M:%S"),
        "from_bot": str(from_bot).strip() or "coordinator",
        "to_bot": str(to_bot).strip() or "all",
        "kind": str(kind).strip() or "debate",
        "text": cleaned_text,
    }

    board_dir = get_squad_board_dir()
    board_dir.mkdir(parents=True, exist_ok=True)
    events_path = board_dir / "live_events.jsonl"
    lock_path = board_dir / ".live_events.lock"

    with _BOARD_LOCK:
        with lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                existing = _read_live_events(events_path, limit=0)
                existing.append(event)
                trimmed = existing[-_MAX_LIVE_EVENTS_STORED:]

                fd, tmp_name = tempfile.mkstemp(
                    prefix=".live_events_",
                    suffix=".jsonl.tmp",
                    dir=str(board_dir),
                )
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                        for item in trimmed:
                            tmp_file.write(json.dumps(item, ensure_ascii=False) + "\n")
                        tmp_file.flush()
                        os.fsync(tmp_file.fileno())
                    os.replace(tmp_name, events_path)
                except Exception:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                    raise
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    return event


def get_squad_state() -> dict[str, Any]:
    """
    Повертає агрегований стан Гаражного Штабу Субботів для маршруту `/api/squad/state`.
    """
    board_dir = get_squad_board_dir()
    bots = [
        _parse_bot_card(board_dir / f"{bot_id}.md", bot_id, default_direction)
        for bot_id, default_direction in SQUAD_BOT_SPECS
    ]
    contracts = _parse_contracts_sync(board_dir / "CONTRACTS_SYNC.md")
    live_events = _read_live_events(
        board_dir / "live_events.jsonl",
        limit=_MAX_LIVE_EVENTS_RETURNED,
    )

    return {
        "updated_at": round(time.time(), 3),
        "bots": bots,
        "contracts": contracts,
        "live_events": live_events,
    }
