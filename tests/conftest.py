"""
tests/conftest.py — Фікстури та сесійна конфігурація для повної герметичності тестів SmartGarage.

Забезпечує:
1. Ізоляцію SMARTGARAGE_DATA_DIR у `pytest_configure` (тимчасова сесійна директорія через
   `tempfile.mkdtemp(prefix="sg_pytest_")`) ДО імпорту будь-якого тестового модуля (зокрема `server.webapp`).
2. Видалення сесійної директорії та перевірку незмінності робочого дерева у `pytest_unconfigure`.
3. По-тестову ізоляцію `isolate_smartgarage_data` для `memory/`, `devices/`, `config/`, `logs/`, `media/`
   та переведення `devices_config` на `config/devices.yaml.example`.
4. Контроль цілісності захищених директорій `config/`, `devices/`, `memory/` — будь-який запис
   у реальні директорії проєкту під час тесту або імпорту призводить до негайної помилки.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PROTECTED_PATHS = [
    REPO_ROOT / "config",
    REPO_ROOT / "devices",
    REPO_ROOT / "memory",
]

# Жоден тест або імпорт не має права записувати в реальні робочі директорії.
IGNORED_DEVICE_FILES: set[str] = set()

_SESSION_DATA_DIR: Path | None = None
_SESSION_INITIAL_SNAPSHOTS: dict[Path, Any] = {}


def _get_path_snapshot(path: Path) -> Any:
    if not path.exists():
        return None
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    snapshot: dict[str, str] = {}
    for p in sorted(path.rglob("*")):
        if (
            p.is_file()
            and not p.name.endswith(".pyc")
            and "__pycache__" not in p.parts
            and p.name not in IGNORED_DEVICE_FILES
        ):
            snapshot[str(p.relative_to(path))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snapshot


def _seed_data_dir(data_dir: Path) -> dict[str, Path]:
    """Ініціалізує ізольовану структуру даних (memory, devices, config, logs, media)."""
    tmp_memory = data_dir / "memory"
    tmp_devices = data_dir / "devices"
    tmp_config = data_dir / "config"
    tmp_logs = data_dir / "logs"
    tmp_media = data_dir / "media"

    for d in (tmp_memory, tmp_devices, tmp_config, tmp_logs, tmp_media):
        d.mkdir(parents=True, exist_ok=True)

    # 1. memory/*.json
    real_memory = REPO_ROOT / "memory"
    if real_memory.exists():
        for f in real_memory.glob("*.json"):
            shutil.copy(f, tmp_memory / f.name)
    real_kb = real_memory / "knowledge_base"
    if real_kb.exists():
        shutil.copytree(real_kb, tmp_memory / "knowledge_base", dirs_exist_ok=True)

    # 2. devices/*.json (без реальних bluetooth_devices.json та presence_devices.json)
    real_devices = REPO_ROOT / "devices"
    if real_devices.exists():
        for f in real_devices.glob("*.json"):
            if f.name not in ("bluetooth_devices.json", "presence_devices.json"):
                shutil.copy(f, tmp_devices / f.name)

    fake_bt = {
        "00:11:22:33:44:01": {
            "name": "JX-BT",
            "in_garage": True,
            "alias": "Музика 1-й поверх",
            "floor": "floor1",
            "type": "speaker",
        },
        "00:11:22:33:44:02": {
            "name": "JBL Clip 5",
            "in_garage": True,
            "alias": "JBL Clip 5 (Гараж)",
            "floor": "garage",
            "type": "speaker",
        },
        "00:11:22:33:44:03": {
            "name": "LYWSD03MMC",
            "in_garage": True,
            "alias": "Підвал",
            "floor": "basement",
            "type": "temperature_sensor",
        },
        "00:11:22:33:44:04": {
            "name": "LYWSD03MMC",
            "in_garage": False,
            "alias": "2-й поверх",
            "floor": "floor2",
            "type": "temperature_sensor",
        },
    }
    (tmp_devices / "bluetooth_devices.json").write_text(
        json.dumps(fake_bt, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    fake_presence = {
        "owner_phone": {
            "id": "owner_phone",
            "name": "Власник Гаража",
            "role": "owner",
            "device_type": "phone",
            "device_name": "Test Owner Phone",
            "classic_mac": "00:11:22:33:44:05",
            "ble_services": [],
            "recent_ble_rpa": ["00:11:22:33:44:05"],
            "status": "away",
            "last_seen": 1794242789.0,
            "last_rssi": -50,
            "proximity": "immediate",
            "auto_welcome": True,
        }
    }
    (tmp_devices / "presence_devices.json").write_text(
        json.dumps(fake_presence, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # 3. config/*
    real_rf = REPO_ROOT / "config" / "rf_mappings.json"
    if real_rf.exists():
        shutil.copy(real_rf, tmp_config / "rf_mappings.json")
    for cfg_name in ("config.yaml", "automation_rules.json", "devices.yaml.example"):
        src_cfg = REPO_ROOT / "config" / cfg_name
        if src_cfg.exists():
            shutil.copy(src_cfg, tmp_config / cfg_name)

    return {
        "root": data_dir,
        "memory": tmp_memory,
        "devices": tmp_devices,
        "config": tmp_config,
        "logs": tmp_logs,
        "media": tmp_media,
    }


def _redirect_devices_config() -> None:
    try:
        import server.devices_config as dev_cfg_mod

        dev_cfg_mod.DEVICES_CONFIG_FILE = REPO_ROOT / "config" / "devices.yaml.example"
        dev_cfg_mod.reload_devices_config()
    except Exception:
        pass


def _redirect_audit_paths(logs_dir: Path) -> None:
    try:
        import server.security.audit as audit_mod

        logs_dir.mkdir(parents=True, exist_ok=True)
        audit_mod.AUDIT_LOG_DIR = logs_dir
        audit_mod.AUDIT_LOG_FILE = logs_dir / "audit.log"
    except Exception:
        pass


def pytest_configure(config: pytest.Config) -> None:
    """Налаштовує герметичне середовище ДО імпорту будь-якого тестового модуля."""
    global _SESSION_DATA_DIR, _SESSION_INITIAL_SNAPSHOTS

    _SESSION_INITIAL_SNAPSHOTS = {p: _get_path_snapshot(p) for p in PROTECTED_PATHS}

    _SESSION_DATA_DIR = Path(tempfile.mkdtemp(prefix="sg_pytest_"))
    dirs = _seed_data_dir(_SESSION_DATA_DIR)

    os.environ["SMARTGARAGE_DATA_DIR"] = str(_SESSION_DATA_DIR)
    os.environ.pop("SMARTGARAGE_BOARD_DIR", None)
    os.environ["TESTING"] = "1"
    os.environ.setdefault("ADMIN_PIN", "9876")
    os.environ.setdefault("ESP32_API_KEY", "ci_test_esp32_key_12345")
    os.environ.setdefault("OPENROUTER_API_KEY", "")

    _redirect_devices_config()
    _redirect_audit_paths(dirs["logs"])


def pytest_unconfigure(config: pytest.Config) -> None:
    """Перевіряє відсутність сесійного забруднення та видаляє тимчасову директорію."""
    global _SESSION_DATA_DIR
    try:
        if _SESSION_INITIAL_SNAPSHOTS:
            for path in PROTECTED_PATHS:
                before = _SESSION_INITIAL_SNAPSHOTS.get(path)
                after = _get_path_snapshot(path)
                if before != after:
                    raise AssertionError(
                        f"SESSION ISOLATION VIOLATION: Protected path '{path}' changed during test session!"
                    )
    finally:
        if _SESSION_DATA_DIR and _SESSION_DATA_DIR.exists():
            shutil.rmtree(_SESSION_DATA_DIR, ignore_errors=True)
            _SESSION_DATA_DIR = None


@pytest.fixture(autouse=True)
def isolate_smartgarage_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Ізолює дані кожного тесту в окремий tmp_path і контролює незмінність config/devices/memory."""
    data_dir = tmp_path / "data"
    dirs = _seed_data_dir(data_dir)

    monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(data_dir))
    monkeypatch.delenv("SMARTGARAGE_BOARD_DIR", raising=False)
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("ADMIN_PIN", "9876")
    monkeypatch.setenv("ESP32_API_KEY", "ci_test_esp32_key_12345")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")

    # Перемикання devices_config на безпечний шаблон devices.yaml.example
    try:
        import server.devices_config as dev_cfg_mod

        monkeypatch.setattr(dev_cfg_mod, "DEVICES_CONFIG_FILE", REPO_ROOT / "config" / "devices.yaml.example")
        dev_cfg_mod.reload_devices_config()
    except Exception:
        pass

    # Перенаправлення audit.log у tmp_path/logs
    if "server.security.audit" in sys.modules:
        try:
            audit_mod = sys.modules["server.security.audit"]
            monkeypatch.setattr(audit_mod, "AUDIT_LOG_DIR", dirs["logs"])
            monkeypatch.setattr(audit_mod, "AUDIT_LOG_FILE", dirs["logs"] / "audit.log")
        except Exception:
            pass

    # Скидання rate limiters та replay-кешу між тестами для стабільності
    if "server.security.auth" in sys.modules:
        try:
            auth_mod = sys.modules["server.security.auth"]
            auth_mod.rate_limiter._attempts.clear()
            auth_mod.tts_rate_limiter.reset()
            auth_mod.command_rate_limiter.reset()
            auth_mod.telemetry_rate_limiter.reset()
        except Exception:
            pass

    # Синхронізація модульних синглтонів server.webapp (якщо вже імпортований)
    if "server.webapp" in sys.modules:
        try:
            webapp_mod = sys.modules["server.webapp"]
            webapp_mod.app.config["TESTING"] = True
            webapp_mod.app.config["STRICT_AUTH"] = False
            monkeypatch.setattr(webapp_mod, "MEDIA_DIR", dirs["media"])
            if hasattr(webapp_mod, "_seen_telemetry_nonces"):
                webapp_mod._seen_telemetry_nonces.clear()

            garage = getattr(webapp_mod, "garage", None)
            if garage is not None:
                if getattr(garage, "presence", None):
                    with garage.presence._lock:
                        garage.presence._load_data()
                        garage.presence._ensure_defaults()
                if getattr(garage, "memory", None):
                    mem_file = dirs["memory"] / "memory.json"
                    if not mem_file.exists():
                        mem_file.write_text("{}", encoding="utf-8")
                    monkeypatch.setattr(garage.memory, "file", mem_file)
                if getattr(garage, "speaker", None):
                    monkeypatch.setattr(garage.speaker, "config_path", dirs["devices"] / "bluetooth_devices.json")
                    monkeypatch.setattr(garage.speaker, "media_dir", dirs["media"])
                if getattr(garage, "telegram", None):
                    monkeypatch.setattr(garage.telegram, "config_path", dirs["config"] / "config.yaml")
                if getattr(garage, "esp32", None) and getattr(garage.esp32, "rf_manager", None):
                    rf_mgr = garage.esp32.rf_manager
                    monkeypatch.setattr(rf_mgr, "_custom_config_path", None, raising=False)
                    if hasattr(rf_mgr, "load_mappings"):
                        rf_mgr.load_mappings()
        except Exception:
            pass

    initial_snapshots = {p: _get_path_snapshot(p) for p in PROTECTED_PATHS}

    yield

    for path in PROTECTED_PATHS:
        before = initial_snapshots[path]
        after = _get_path_snapshot(path)
        assert before == after, (
            f"TEST ISOLATION VIOLATION: Test modified protected workspace file/directory '{path}'! "
            f"All writes must use SMARTGARAGE_DATA_DIR / tmp_path."
        )
