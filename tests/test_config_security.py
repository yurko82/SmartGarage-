"""
tests/test_config_security.py — Тести конфігурації, секретів, audit.py та devices_config.py
"""
import json
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestAuditLoggingIsolation:
    def test_audit_log_writes_to_smartgarage_logs_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from server.security.audit import audit_log, get_audit_log_file

        data_dir = tmp_path / "isolated_audit"
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(data_dir))

        cid = audit_log(
            source="web",
            action="test_login",
            result="SUCCESS",
            details={"pin": "9876", "token": "secret_abc", "note": "visible"},
            actor="tester",
        )

        log_file = get_audit_log_file()
        assert log_file == data_dir / "logs" / "audit.log"
        assert log_file.exists()

        lines = log_file.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["correlation_id"] == cid
        assert entry["action"] == "test_login"
        assert entry["details"]["pin"] == "[REDACTED]"
        assert entry["details"]["token"] == "[REDACTED]"
        assert entry["details"]["note"] == "visible"

    def test_audit_log_switches_directory_dynamically(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from server.security.audit import audit_log, get_audit_log_file

        dir_a = tmp_path / "dir_a"
        dir_b = tmp_path / "dir_b"

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir_a))
        audit_log("system", "event_a", "SUCCESS")
        assert (dir_a / "logs" / "audit.log").exists()
        assert get_audit_log_file() == dir_a / "logs" / "audit.log"

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir_b))
        audit_log("system", "event_b", "SUCCESS")
        assert (dir_b / "logs" / "audit.log").exists()
        assert get_audit_log_file() == dir_b / "logs" / "audit.log"
        assert "event_b" in (dir_b / "logs" / "audit.log").read_text(encoding="utf-8")
        assert "event_b" not in (dir_a / "logs" / "audit.log").read_text(encoding="utf-8")

    def test_audit_module_resolves_logs_dynamically_on_fresh_import(self, tmp_path: Path):
        import os
        import subprocess
        import sys

        isolated_dir = tmp_path / "fresh_import"
        env = os.environ.copy()
        env["SMARTGARAGE_DATA_DIR"] = str(isolated_dir)
        env["PYTHONPATH"] = str(REPO_ROOT)

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import server.security.audit as a; "
                    "assert not hasattr(a, 'AUDIT_LOG_DIR'); "
                    "assert not hasattr(a, 'AUDIT_LOG_FILE'); "
                    "print(a.get_audit_log_file())"
                ),
            ],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert Path(proc.stdout.strip()) == isolated_dir / "logs" / "audit.log"
        assert not (tmp_path / "logs").exists()

    def test_sanitize_data_redacts_nested_and_bearer(self):
        from server.security.audit import sanitize_data

        payload = {
            "nested": [{"password": "p1", "api_key": "k1"}],
            "header": "Bearer super.secret.jwt",
            "safe": 42,
        }
        cleaned = sanitize_data(payload)
        assert cleaned["nested"][0]["password"] == "[REDACTED]"
        assert cleaned["nested"][0]["api_key"] == "[REDACTED]"
        assert cleaned["header"] == "Bearer [REDACTED]"
        assert cleaned["safe"] == 42
        assert sanitize_data("Auth: Bearer abc.def-123") == "Auth: Bearer [REDACTED]"


class TestConfigAndSecretsHygiene:
    def test_config_yaml_sanitized_and_canonical_port(self):
        raw_text = (REPO_ROOT / "config" / "config.yaml").read_text(encoding="utf-8")
        assert "464515219" not in raw_text
        assert "192.168.100." not in raw_text
        assert "YOUR_MQTT_PASSWORD" not in raw_text

        cfg = yaml.safe_load(raw_text)
        assert cfg["server"]["port"] == 5000
        assert cfg["telegram"]["admin_chat_id"] is None
        assert cfg["mqtt"]["password"] == ""
        assert cfg["esp32"]["host"] == ""
        assert cfg["projector"]["ip"] == ""
        assert cfg["projector"]["dlna_uuid"] == ""

    def test_config_env_overrides(self, monkeypatch: pytest.MonkeyPatch):
        from server.config import load_config

        monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "123456789")
        monkeypatch.setenv("MQTT_USER", "garage_mqtt")
        monkeypatch.setenv("MQTT_PASSWORD", "mqtt_pass_123")
        monkeypatch.setenv("SERVER_PORT", "5055")
        monkeypatch.setenv("ESP32_HOST", "192.0.2.50")
        monkeypatch.setenv("PROJECTOR_IP", "192.0.2.60")
        monkeypatch.setenv("PROJECTOR_DLNA_UUID", "test-dlna-uuid")

        cfg = load_config()
        assert cfg["telegram"]["admin_chat_id"] == 123456789
        assert cfg["mqtt"]["username"] == "garage_mqtt"
        assert cfg["mqtt"]["password"] == "mqtt_pass_123"
        assert cfg["server"]["port"] == 5055
        assert cfg["esp32"]["host"] == "192.0.2.50"
        assert cfg["projector"]["ip"] == "192.0.2.60"
        assert cfg["projector"]["dlna_uuid"] == "test-dlna-uuid"

    def test_config_invalid_numeric_env_handles_safely(self, monkeypatch: pytest.MonkeyPatch):
        from server.config import load_config

        monkeypatch.setenv("SERVER_PORT", "not_an_int")
        monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "custom_channel")

        cfg = load_config()
        assert cfg["server"]["port"] == 5000
        assert cfg["telegram"]["admin_chat_id"] == "custom_channel"


class TestDevicesConfig:
    def test_projector_config_and_existing_helpers_from_example(self, monkeypatch: pytest.MonkeyPatch):
        import server.devices_config as dev_cfg

        monkeypatch.setattr(dev_cfg, "DEVICES_CONFIG_FILE", REPO_ROOT / "config" / "devices.yaml.example")
        dev_cfg.reload_devices_config()

        proj = dev_cfg.get_projector_config()
        assert proj["mac"] == "00:11:22:33:44:05"
        assert proj["ip"] == "192.0.2.191"
        assert proj["dlna_uuid"] == "00000000-0000-0000-0000-000000000000"
        assert proj["name"] == "HY350MAX"

        # Сумісність з наявними хелперами
        assert dev_cfg.get_speaker_config("floor1")["mac"] == "00:11:22:33:44:01"
        assert dev_cfg.get_sensor_config("basement")["mac"] == "00:11:22:33:44:03"
        assert dev_cfg.get_owner_mac() == "00:11:22:33:44:05"
        assert len(dev_cfg.get_configured_speakers_list()) == 2

    def test_projector_config_missing_section_returns_empty_dict(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        import server.devices_config as dev_cfg

        minimal_cfg = tmp_path / "devices.yaml"
        minimal_cfg.write_text("speakers: {}\n", encoding="utf-8")
        monkeypatch.setattr(dev_cfg, "DEVICES_CONFIG_FILE", minimal_cfg)
        dev_cfg.reload_devices_config()

        assert dev_cfg.get_projector_config() == {}
