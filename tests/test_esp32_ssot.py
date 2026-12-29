"""
tests/test_esp32_ssot.py — Контрактні тести безпеки та Single Source of Truth для ESP32, RF та Projector.
Перевіряє:
1. Автентифікацію X-ESP32-Key (і зворотну сумісність X-API-Key / Bearer) у verify_esp32_auth та _send_request().
2. Принцип Single Source of Truth: відмова/офлайн ESP32 при light_on/off та fan_on/off не мутує state.
3. Коректну обробку MQTT smartgarage/rf/rx через RfManager.process_rf_event.
4. Відсутність підробки tx_state=0x13 при відправці RF через MQTT (status='pending_mqtt').
5. Валідацію діапазонів телеметрії та не-dict floors для MQTT і HTTP.
6. Завантаження MAC-адреси проєктора з конфігурації без хардкоду.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.devices.esp32 import ESP32Controller, validate_telemetry_payload
from server.devices.projector import ProjectorController
from server.devices.rf_manager import RfManager
from server.security.auth import verify_esp32_auth


def test_verify_esp32_auth_with_x_esp32_key(monkeypatch):
    from flask import Flask

    app = Flask(__name__)
    app.config["TESTING"] = True
    monkeypatch.setenv("ESP32_API_KEY", "esp32_super_secret_key")

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        headers={"X-ESP32-Key": "esp32_super_secret_key", "X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is True

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        headers={"X-API-Key": "esp32_super_secret_key", "X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is True

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        headers={"Authorization": "Bearer esp32_super_secret_key", "X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is True

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        headers={"X-ESP32-Key": "wrong_key", "X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is False

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        headers={"X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is False


def test_non_ascii_auth_and_csrf_do_not_raise_typeerror(monkeypatch):
    from flask import Flask, jsonify

    from server.security.auth import init_session_security, require_auth, verify_pin_secure

    monkeypatch.setenv("ADMIN_PIN", "9876")
    monkeypatch.setenv("ESP32_API_KEY", "esp32_super_secret_key")

    # 1. verify_pin_secure з кирилицею та емодзі не кидає TypeError
    assert verify_pin_secure("пароль123") is False
    assert verify_pin_secure("🔑9876") is False

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["STRICT_AUTH"] = True
    init_session_security(app)

    @app.route("/test/protected", methods=["POST"])
    @require_auth
    def protected_route():
        return jsonify({"success": True}), 200

    # 2. verify_esp32_auth з не-ASCII у заголовках і JSON не кидає TypeError
    for headers in (
        {"X-ESP32-Key": "ключ🔑", "X-Enforce-Auth": "true"},
        {"X-API-Key": "ключ_кирилиця", "X-Enforce-Auth": "true"},
        {"Authorization": "Bearer пароль🔑", "X-Enforce-Auth": "true"},
    ):
        with app.test_request_context("/api/esp32/telemetry", method="POST", headers=headers):
            assert verify_esp32_auth() is False

    with app.test_request_context(
        "/api/esp32/telemetry",
        method="POST",
        json={"api_key": "ключ🔑"},
        headers={"X-Enforce-Auth": "true"},
    ):
        assert verify_esp32_auth() is False

    # 3. require_auth з не-ASCII PIN та CSRF токеном повертає 401/403, а не 500
    client = app.test_client()
    resp_pin = client.post("/test/protected", headers={"X-Admin-PIN": "пароль🔑", "X-Enforce-Auth": "true"})
    assert resp_pin.status_code == 401

    resp_bearer = client.post("/test/protected", headers={"Authorization": "Bearer пароль🔑", "X-Enforce-Auth": "true"})
    assert resp_bearer.status_code == 401

    # Використовуємо сесію з валідним CSRF токеном та надсилаємо не-ASCII CSRF у заголовку і тілі
    with client.session_transaction() as sess:
        sess["authenticated"] = True
        sess["login_time"] = time.time()
        sess["csrf_token"] = "valid_ascii_csrf_token_123"
    resp_csrf_hdr = client.post(
        "/test/protected",
        headers={"X-CSRF-Token": "токен🔑", "X-Enforce-Auth": "true"},
    )
    assert resp_csrf_hdr.status_code == 403

    resp_csrf_body = client.post(
        "/test/protected",
        json={"csrf_token": "токен_кирилиця"},
        headers={"X-Enforce-Auth": "true"},
    )
    assert resp_csrf_body.status_code == 403

    resp_ok = client.post(
        "/test/protected",
        headers={"X-CSRF-Token": "valid_ascii_csrf_token_123", "X-Enforce-Auth": "true"},
    )
    assert resp_ok.status_code == 200


def test_esp32_send_request_attaches_x_esp32_key_and_enforces_ssot(monkeypatch):
    received_headers: list[dict[str, str]] = []
    server_mode = {"fail": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            received_headers.append({k.lower(): v for k, v in self.headers.items()})
            if server_mode["fail"]:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"status":"error"}')
                return

            if self.headers.get("X-ESP32-Key") != "unit_test_esp32_key_999":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"status":"error","error":"Unauthorized"}')
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if self.path == "/api/light/on":
                self.wfile.write(b'{"status":"ok","light":true}')
            elif self.path == "/api/light/off":
                self.wfile.write(b'{"status":"ok","light":false}')
            elif self.path == "/api/fan/on":
                self.wfile.write(b'{"status":"ok","fan":true}')
            elif self.path == "/api/fan/off":
                self.wfile.write(b'{"status":"ok","fan":false}')
            else:
                self.wfile.write(b'{"status":"ok"}')

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setenv("ESP32_API_KEY", "unit_test_esp32_key_999")
    ctrl = ESP32Controller(host="127.0.0.1", port=port, mode="http")
    try:
        # 1. Success over real HTTP with X-ESP32-Key
        assert ctrl.light_on() is True
        assert ctrl.last_command_ok is True
        assert ctrl.state["light"] is True
        assert received_headers[-1].get("x-esp32-key") == "unit_test_esp32_key_999"
        assert received_headers[-1].get("x-api-key") == "unit_test_esp32_key_999"

        # 2. Failure / 500 error MUST NOT mutate state
        server_mode["fail"] = True
        assert ctrl.light_off() is False
        assert ctrl.last_command_ok is False
        assert ctrl.state["light"] is True  # unchanged!

        # 3. Successful light_off updates state to False and marks last_command_ok=True
        server_mode["fail"] = False
        assert ctrl.light_off() is False
        assert ctrl.last_command_ok is True
        assert ctrl.state["light"] is False

        # 4. Offline fan_on/off MUST NOT mutate state
        server_mode["fail"] = True
        assert ctrl.fan_on() is False
        assert ctrl.last_command_ok is False
        assert ctrl.state["fan"] is False

        server_mode["fail"] = False
        assert ctrl.fan_on() is True
        assert ctrl.last_command_ok is True
        assert ctrl.state["fan"] is True

        server_mode["fail"] = True
        assert ctrl.fan_off() is False
        assert ctrl.last_command_ok is False
        assert ctrl.state["fan"] is True  # unchanged!
    finally:
        ctrl.close()
        httpd.shutdown()
        httpd.server_close()


def test_esp32_offline_http_no_state_mutation():
    ctrl = ESP32Controller(host="127.0.0.1", port=1, mode="http")
    try:
        with patch.object(ctrl, "_send_request", return_value=None):
            ctrl.state["light"] = False
            assert ctrl.light_on() is False
            assert ctrl.last_command_ok is False
            assert ctrl.state["light"] is False

            ctrl.state["light"] = True
            assert ctrl.light_off() is False
            assert ctrl.last_command_ok is False
            assert ctrl.state["light"] is True

            ctrl.state["fan"] = False
            assert ctrl.fan_on() is False
            assert ctrl.last_command_ok is False
            assert ctrl.state["fan"] is False

            ctrl.state["fan"] = True
            assert ctrl.fan_off() is False
            assert ctrl.last_command_ok is False
            assert ctrl.state["fan"] is True
    finally:
        ctrl.close()


def test_mqtt_rf_rx_calls_process_rf_event_and_triggers_zone_off(tmp_path: Path):
    ctrl = ESP32Controller(mode="mock")
    try:
        ctrl.rf_manager = RfManager(config_path=tmp_path / "rf.json")
        ctrl.rf_manager.set_mapping(code=998877, zone="basement_light", name="Тест кнопка")

        with patch.object(ctrl, "light_off_zone", return_value=True) as mock_off:
            payload = json.dumps({"code": 998877, "bits": 24, "proto": 1, "delay": 320})
            ctrl._handle_mqtt_message("smartgarage/rf/rx", payload)

            mock_off.assert_called_once_with("basement_light")
            assert ctrl.state["last_rf_sniffed"]["code"] == 998877
            assert ctrl.state["last_rf_sniffed"]["mode"] == "mqtt"
    finally:
        ctrl.close()


def test_rf_transmit_over_mqtt_does_not_fake_hardware_tx_state():
    ctrl = ESP32Controller(mode="http")
    ctrl._rf_ack_timeout_sec = 0.1
    try:
        mock_mqtt = MagicMock()
        mock_mqtt.is_connected.return_value = True
        mock_info = MagicMock()
        mock_info.rc = 0
        mock_mqtt.publish.return_value = mock_info
        ctrl._mqtt_client = mock_mqtt
        ctrl._esp32_mqtt_online = True

        ok = ctrl.rf_transmit(15835393, zone="basement_light", action="off")
        assert ok is False
        assert ctrl.last_rf_tx_result is not None
        assert ctrl.last_rf_tx_result["status"] == "timeout_unknown"
        assert ctrl.last_rf_tx_result["delivery_status"] == "timeout_unknown"
        assert ctrl.last_rf_tx_result["tx_ok"] is False
        assert ctrl.last_rf_tx_result["tx_state"] is None
        assert ctrl.last_rf_tx_result["rx_restored"] is None
        assert ctrl.last_rf_tx_result["relay_state_confirmed"] is False
    finally:
        ctrl.close()


def test_telemetry_validation_shared_for_mqtt_and_http():
    ok, err = validate_telemetry_payload({"temperature": 22.5, "humidity": 55, "floors": {"floor1": {"temperature": 22.5}}})
    assert ok is True
    assert err is None

    # Out-of-range temperature, humidity, battery, and non-dict floors
    assert validate_telemetry_payload({"temperature": 150.0})[0] is False
    assert validate_telemetry_payload({"humidity": 120.0})[0] is False
    assert validate_telemetry_payload({"battery": -5})[0] is False
    assert validate_telemetry_payload({"floors": ["not", "a", "dict"]})[0] is False
    assert validate_telemetry_payload({"floors": {"floor1": {"humidity": 999}}})[0] is False

    ctrl = ESP32Controller(mode="mock")
    try:
        before_seen = ctrl.state.get("last_seen")
        assert ctrl.update_from_webhook({"temperature": 999.0}, transport="mqtt") is False
        assert ctrl.update_from_webhook({"floors": ["bad"]}, transport="mqtt") is False
        assert ctrl.state.get("last_seen") == before_seen

        ctrl._handle_mqtt_message("smartgarage/esp32/telemetry", json.dumps({"humidity": 250.0}))
        assert ctrl.state.get("humidity") is None
    finally:
        ctrl.close()


def test_projector_ipv6_discovery_uses_configured_mac():
    proj = ProjectorController(ip="127.0.0.1", mac="00:11:22:33:44:77")
    fake_neigh = "fe80::1234 dev wlan0 lladdr 00:11:22:33:44:77 REACHABLE\n"
    completed = MagicMock(stdout=fake_neigh)
    with patch("subprocess.run", return_value=completed):
        ip6 = proj.discover_ipv6_projector()
    assert ip6 == "fe80::1234%wlan0"

    proj_empty = ProjectorController(ip="127.0.0.1", mac="")
    proj_empty.mac = ""
    with patch("server.devices_config.get_devices_config", return_value={}):
        assert proj_empty.discover_ipv6_projector() is None


def test_mqtt_contract_topics_and_fields_match_firmware_and_server():
    """Contract test: docs/MQTT_CONTRACT.md, esp32/include/config.h and server/devices/esp32.py must agree on topics and fields."""
    root = Path(__file__).resolve().parent.parent
    contract_text = (root / "docs" / "MQTT_CONTRACT.md").read_text(encoding="utf-8")
    config_h_text = (root / "esp32" / "include" / "config.h").read_text(encoding="utf-8")
    esp32_py_text = (root / "server" / "devices" / "esp32.py").read_text(encoding="utf-8")
    net_mgr_text = (root / "esp32" / "src" / "modules" / "network_manager.cpp").read_text(encoding="utf-8")

    canonical_topics = [
        "smartgarage/esp32/status",
        "smartgarage/esp32/telemetry",
        "smartgarage/esp32/rf/event",
        "smartgarage/esp32/cmd/relay",
        "smartgarage/esp32/cmd/rf_tx",
        "smartgarage/esp32/ack",
    ]
    for topic in canonical_topics:
        assert topic in contract_text, f"Missing {topic} in docs/MQTT_CONTRACT.md"
        assert topic in config_h_text, f"Missing {topic} in esp32/include/config.h"
        short_suffix = topic.replace("smartgarage/", "")
        assert short_suffix in esp32_py_text, f"Missing {short_suffix} in server/devices/esp32.py"

    for field in ("v", "req_id", "status", "code", "target", "action"):
        assert f'"{field}"' in contract_text, f"Missing field {field} in docs/MQTT_CONTRACT.md"
        assert field in net_mgr_text, f"Missing field {field} in network_manager.cpp"
        assert field in esp32_py_text, f"Missing field {field} in server/devices/esp32.py"

    assert "s_recentAckCache[16]" in net_mgr_text
    assert "duplicate" in net_mgr_text


def test_mqtt_ack_positive_timeout_nack_lwt_and_duplicate():
    """Verify MQTT desired/pending vs reported/confirmed state across ACK, PUBACK-only timeout, NACK, LWT offline, and duplicate ACK."""
    ctrl = ESP32Controller(mode="http")
    try:
        mock_mqtt = MagicMock()
        mock_mqtt.is_connected.return_value = True
        mock_info = MagicMock()
        mock_info.rc = 0
        ctrl._mqtt_client = mock_mqtt
        ctrl._esp32_mqtt_online = True
        ctrl.state["online"] = True
        ctrl.state["light"] = False

        # 1. Positive device ACK
        def publish_with_ok_ack(topic, body, qos=1, retain=False):
            data = json.loads(body)
            req_id = data["req_id"]

            def _send_ack():
                time.sleep(0.02)
                ctrl._handle_mqtt_message(
                    "smartgarage/esp32/ack",
                    json.dumps({"v": 1, "req_id": req_id, "status": "ok", "target": "light", "action": "on", "duplicate": False}),
                )

            threading.Thread(target=_send_ack, daemon=True).start()
            return mock_info

        mock_mqtt.publish.side_effect = publish_with_ok_ack
        assert ctrl.light_on() is True
        assert ctrl.last_command_ok is True
        assert ctrl.state["light"] is True
        assert ctrl.state["ack_status"] == "ok"
        assert ctrl.pending_commands == {}

        # 2. Duplicate ACK delivery with same req_id must not crash or corrupt reported state
        ctrl._handle_mqtt_message(
            "smartgarage/esp32/ack",
            json.dumps({"v": 1, "req_id": "req-dup-1", "status": "ok", "target": "light", "action": "on", "duplicate": True}),
        )
        assert ctrl.state["light"] is True

        # 3. PUBACK only (broker accepts publish, no device ACK -> timeout) MUST NOT mutate reported state
        mock_mqtt.publish.side_effect = lambda topic, body, qos=1, retain=False: mock_info
        ok_timeout = ctrl._send_mqtt_command_with_ack(
            "smartgarage/esp32/cmd/relay",
            {"v": 1, "target": "light", "action": "off"},
            target="light",
            desired_value=False,
            timeout=0.08,
        )
        assert ok_timeout is False
        assert ctrl.last_command_ok is False
        assert ctrl.state["light"] is True  # reported unchanged!
        assert ctrl.desired_state["light"] is False
        assert ctrl.state["ack_status"] == "timeout"
        assert ctrl.pending_commands == {}

        # 4. NACK (status="error") MUST NOT mutate reported state
        def publish_with_nack(topic, body, qos=1, retain=False):
            data = json.loads(body)
            req_id = data["req_id"]

            def _send_nack():
                time.sleep(0.02)
                ctrl._handle_mqtt_message(
                    "smartgarage/esp32/ack",
                    json.dumps({"v": 1, "req_id": req_id, "status": "error", "target": "light", "action": "off"}),
                )

            threading.Thread(target=_send_nack, daemon=True).start()
            return mock_info

        mock_mqtt.publish.side_effect = publish_with_nack
        ok_nack = ctrl._send_mqtt_command_with_ack(
            "smartgarage/esp32/cmd/relay",
            {"v": 1, "target": "light", "action": "off"},
            target="light",
            desired_value=False,
            timeout=0.5,
        )
        assert ok_nack is False
        assert ctrl.last_command_ok is False
        assert ctrl.state["light"] is True  # reported still unchanged!
        assert ctrl.state["ack_status"] == "error"

        # 5. Offline LWT disables MQTT command path without mutating reported state
        ctrl._handle_mqtt_message("smartgarage/esp32/status", "offline")
        assert ctrl._esp32_mqtt_online is False
        assert ctrl.state["online"] is False
        assert ctrl._can_use_mqtt() is False
        with patch.object(ctrl, "_send_request", return_value=None):
            assert ctrl.light_off() is False
            assert ctrl.last_command_ok is False
            assert ctrl.state["light"] is True
    finally:
        ctrl.close()

