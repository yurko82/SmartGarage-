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


class TestProvisionMosquittoScript:
    def test_provision_mosquitto_generates_0600_password_file(self, tmp_path: Path):
        import os
        import stat
        import subprocess

        env_file = tmp_path / ".env"
        env_file.write_text("MQTT_USER=garage_user\nMQTT_PASSWORD=StrongPass2026!\n", encoding="utf-8")
        out_file = tmp_path / "mosquitto" / "password.txt"

        env = os.environ.copy()
        env.pop("MQTT_USER", None)
        env.pop("MQTT_PASSWORD", None)
        env["MOSQUITTO_ENV_FILE"] = str(env_file)
        env["MOSQUITTO_PASSWD_OUT"] = str(out_file)
        env["MOSQUITTO_NO_DOCKER"] = "1"

        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "provision_mosquitto.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert out_file.exists()
        assert stat.S_IMODE(out_file.stat().st_mode) == 0o600
        content = out_file.read_text(encoding="utf-8").strip()
        assert content.startswith("garage_user:")

    @pytest.mark.parametrize(
        "password_value",
        ["", "short7", "YOUR_MQTT_PASSWORD", "changeme", "password"],
    )
    def test_provision_mosquitto_rejects_weak_or_placeholder_passwords(
        self, tmp_path: Path, password_value: str
    ):
        import os
        import subprocess

        env_file = tmp_path / ".env"
        env_file.write_text(f"MQTT_USER=smartgarage\nMQTT_PASSWORD={password_value}\n", encoding="utf-8")
        out_file = tmp_path / "password.txt"

        env = os.environ.copy()
        env.pop("MQTT_USER", None)
        env.pop("MQTT_PASSWORD", None)
        env["MOSQUITTO_ENV_FILE"] = str(env_file)
        env["MOSQUITTO_PASSWD_OUT"] = str(out_file)
        env["MOSQUITTO_NO_DOCKER"] = "1"

        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "provision_mosquitto.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 1
        assert not out_file.exists()
        assert "[ПОМИЛКА]" in proc.stderr


class TestSmokeScriptAndSystemdConsistency:
    @staticmethod
    def _make_exec_script(path: Path, body: str) -> Path:
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_smoke_full_green_when_services_and_pio_active(self, tmp_path: Path):
        import os
        import subprocess

        fake_systemctl = self._make_exec_script(tmp_path / "systemctl", "#!/usr/bin/env bash\nexit 0\n")
        fake_pio = self._make_exec_script(tmp_path / "pio", "#!/usr/bin/env bash\nexit 0\n")

        env = os.environ.copy()
        env["SMOKE_FAST_TESTS"] = "1"
        env["SYSTEMCTL_BIN"] = str(fake_systemctl)
        env["PIO_BIN"] = str(fake_pio)

        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "smoke.sh")],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "ЗЕЛЕНИЙ СТАН" in proc.stdout

    def test_smoke_full_fails_when_service_inactive(self, tmp_path: Path):
        import os
        import subprocess

        fake_systemctl = self._make_exec_script(
            tmp_path / "systemctl",
            "#!/usr/bin/env bash\nif [[ \"$*\" == *\"mosquitto\"* ]]; then exit 3; fi\nexit 0\n",
        )
        fake_pio = self._make_exec_script(tmp_path / "pio", "#!/usr/bin/env bash\nexit 0\n")

        env = os.environ.copy()
        env["SMOKE_FAST_TESTS"] = "1"
        env["SYSTEMCTL_BIN"] = str(fake_systemctl)
        env["PIO_BIN"] = str(fake_pio)

        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "smoke.sh")],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0
        assert "[FAIL]" in proc.stdout + proc.stderr
        assert "ЗЕЛЕНИЙ СТАН" not in proc.stdout

    def test_smoke_reports_skip_optional_without_green_when_pio_missing(self, tmp_path: Path):
        import os
        import subprocess

        fake_systemctl = self._make_exec_script(tmp_path / "systemctl", "#!/usr/bin/env bash\nexit 0\n")

        env = os.environ.copy()
        env["SMOKE_FAST_TESTS"] = "1"
        env["SYSTEMCTL_BIN"] = str(fake_systemctl)
        env["PIO_BIN"] = ""

        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "smoke.sh")],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "SKIP/OPTIONAL" in proc.stdout
        assert "ЗЕЛЕНИЙ СТАН" not in proc.stdout

    def test_systemd_units_overrides_and_run_server_consistent(self, tmp_path: Path):
        import os
        import subprocess

        unit_cfg = (REPO_ROOT / "config" / "systemd" / "smartgarage.service").read_text(encoding="utf-8")
        unit_root = (REPO_ROOT / "smartgarage.service").read_text(encoding="utf-8")
        assert unit_cfg == unit_root
        assert "ExecStart=%h/AI/SmartGarage/scripts/run_server.sh" in unit_cfg
        assert "WantedBy=default.target" in unit_cfg
        assert "User=%u" not in unit_cfg
        assert "Group=%u" not in unit_cfg
        assert "SupplementaryGroups=" not in unit_cfg

        ov_cfg = (REPO_ROOT / "config" / "systemd" / "smartgarage.service.d" / "override.conf").read_text(encoding="utf-8")
        ov_root = (REPO_ROOT / "systemd" / "overrides" / "smartgarage.service.d" / "override.conf").read_text(
            encoding="utf-8"
        )
        assert ov_cfg == ov_root

        fake_venv = tmp_path / "custom_venv"
        (fake_venv / "bin").mkdir(parents=True)
        fake_py = self._make_exec_script(fake_venv / "bin" / "python", "#!/usr/bin/env bash\nexit 0\n")

        env = os.environ.copy()
        env["SMARTGARAGE_VENV"] = str(fake_venv)
        env["SMARTGARAGE_PRINT_PYTHON"] = "1"
        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "run_server.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert Path(proc.stdout.strip()) == fake_py

    def test_tts_config_and_docker_compose_mqtt_binding(self):
        cfg = yaml.safe_load((REPO_ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
        assert cfg["tts"]["provider"] == "edge"
        assert cfg["tts"]["model"] == ""
        assert cfg["tts"]["fallback_provider"] == ""

        compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        assert "${MQTT_BIND_ADDRESS:-0.0.0.0}:${MQTT_PORT:-1883}:1883" in compose_text
        assert "${MQTT_WS_BIND_ADDRESS:-127.0.0.1}:9001:9001" in compose_text

