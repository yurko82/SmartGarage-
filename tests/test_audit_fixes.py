"""Регресійні тести за підсумками інженерного аудиту SmartGarage."""

import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.devices.esp32 import ESP32Controller
from server.devices.rf_manager import RfManager


REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_controller(tmp_path: Path) -> ESP32Controller:
    ctrl = ESP32Controller(mode="network", host="127.0.0.1")
    ctrl.rf_manager = RfManager(config_path=tmp_path / "rf_mappings.json")
    ctrl.mqtt_topic_prefix = "smartgarage"
    ctrl._rf_ack_timeout_sec = 0.25
    return ctrl


class TestMqttNamespaceIsolation:
    def test_d1_telemetry_does_not_overwrite_esp32_state_or_other_floors(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        ctrl.state.update({
            "online": True,
            "transport": "mqtt",
            "wifi_ip": "192.168.1.100",
            "temperature": 11.5,
            "floors": {
                "floor1": {"online": True, "temperature": 11.5, "humidity": 60},
                "floor2": {"online": True, "temperature": 7.2, "humidity": 75},
            },
        })
        ctrl.nodes["esp32"].update({"online": True, "transport": "mqtt", "wifi_ip": "192.168.1.100"})

        d1_payload = json.dumps({
            "node": "esp8266_basement",
            "wifi_ip": "192.168.1.106",
            "wifi_rssi": -33,
            "basement_light": False,
            "basement_motion": True,
            "temperature": None,
            "floors": {
                "basement": {"online": True, "temperature": 8.9, "humidity": 82},
            },
        })
        ctrl._handle_mqtt_message("smartgarage/esp8266_basement/telemetry", d1_payload)

        # Основний ESP32 не зачеплений
        assert ctrl.state["online"] is True
        assert ctrl.state["transport"] == "mqtt"
        assert ctrl.state["wifi_ip"] == "192.168.1.100"
        assert ctrl.state["temperature"] == 11.5
        # Інші поверхи збережені, підвал об'єднаний
        assert ctrl.state["floors"]["floor1"]["temperature"] == 11.5
        assert ctrl.state["floors"]["floor2"]["temperature"] == 7.2
        assert ctrl.state["floors"]["basement"]["temperature"] == 8.9
        # D1 збережений у власному вузлі
        assert ctrl.nodes["esp8266_basement"]["wifi_ip"] == "192.168.1.106"
        assert ctrl.nodes["esp8266_basement"]["basement_motion"] is True

    def test_status_lwt_updates_only_corresponding_node(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        ctrl._handle_mqtt_message("smartgarage/esp32/status", "online")
        ctrl._handle_mqtt_message("smartgarage/esp8266_basement/status", "online")
        assert ctrl.nodes["esp32"]["online"] is True
        assert ctrl.nodes["esp8266_basement"]["online"] is True

        ctrl._handle_mqtt_message("smartgarage/esp8266_basement/status", "offline")
        assert ctrl.nodes["esp8266_basement"]["online"] is False
        assert ctrl.nodes["esp32"]["online"] is True
        assert ctrl.state["online"] is True

    def test_d1_firmware_does_not_subscribe_to_central_rf_tx(self):
        ino = (REPO_ROOT / "esp8266_basement" / "src" / "main.cpp").read_text(encoding="utf-8")
        assert 'smartgarage/esp8266_basement/status' in ino
        assert 'smartgarage/esp8266_basement/telemetry' in ino
        assert 'smartgarage/esp8266_basement/rf/rx' in ino
        assert 'smartgarage/esp32/cmd/rf_tx' not in ino
        assert 'smartgarage/rf/tx' not in ino


class TestD1RfRxPathAnd22Bit:
    def test_accepts_22bit_code_preserving_metadata(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        ctrl.rf_manager.start_learning(120)
        payload = json.dumps({
            "v": 1,
            "node": "esp8266_basement",
            "code": 909384,
            "hex": "0xDE048",
            "bit_length": 22,
            "protocol": 5,
            "pulse_length": 741,
        })
        res = ctrl._handle_rf_rx_payload("smartgarage/esp8266_basement/rf/rx", payload, source_node="esp8266_basement")
        assert res["status"] == "learning"
        ev = ctrl.state["last_rf_sniffed"]
        assert ev["code"] == 909384
        assert ev["bits"] == 22
        assert ev["bit_length"] == 22
        assert ev["protocol"] == 5
        assert ev["pulse_length"] == 741

    @pytest.mark.parametrize("bad_payload", ["", "not-json", "[]", '{"code":0,"bits":24}', '{"code":123,"bits":0}', '{"code":"abc","bits":24}'])
    def test_rejects_invalid_rf_rx_payload(self, tmp_path, bad_payload):
        ctrl = _make_controller(tmp_path)
        res = ctrl._handle_rf_rx_payload("smartgarage/esp8266_basement/rf/rx", bad_payload, source_node="esp8266_basement")
        assert res["status"] == "rejected"


class TestTrustworthyRfTxAck:
    def _enable_mqtt(self, ctrl: ESP32Controller):
        ctrl._mqtt_client = MagicMock()
        ctrl._mqtt_client.is_connected.return_value = True
        ctrl._esp32_mqtt_online = True
        ctrl.state["transport"] = "mqtt"

    def test_positive_ack_confirms_transmitter_only_not_relay_state(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        self._enable_mqtt(ctrl)

        def fake_publish(topic, payload, qos=1, retain=False):
            req_id = payload["req_id"]
            threading.Timer(0.03, lambda: ctrl._handle_mqtt_message(
                "smartgarage/esp32/ack",
                json.dumps({"v": 1, "node": "esp32", "req_id": req_id, "status": "ok", "action": "rf_tx"}),
            )).start()
            return True

        ctrl._publish_mqtt = fake_publish
        ok = ctrl.rf_transmit(8100072, zone="basement_light", action="on", delay=354)
        assert ok is True
        assert ctrl.last_rf_tx_result["delivery_status"] == "transmitter_confirmed"
        assert ctrl.last_rf_tx_result["transmitter_confirmed"] is True
        assert ctrl.last_rf_tx_result["relay_state_confirmed"] is False

    def test_negative_ack_marks_tx_failed(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        self._enable_mqtt(ctrl)

        def fake_publish(topic, payload, qos=1, retain=False):
            req_id = payload["req_id"]
            threading.Timer(0.03, lambda: ctrl._handle_mqtt_message(
                "smartgarage/esp32/ack",
                json.dumps({"v": 1, "node": "esp32", "req_id": req_id, "status": "error", "action": "rf_tx"}),
            )).start()
            return True

        ctrl._publish_mqtt = fake_publish
        ok = ctrl.rf_transmit(8100072, zone="basement_light", action="on", delay=354)
        assert ok is False
        assert ctrl.last_rf_tx_result["tx_ok"] is False
        assert ctrl.last_rf_tx_result["delivery_status"] == "tx_failed"

    def test_timeout_without_ack_is_timeout_unknown_not_success(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        self._enable_mqtt(ctrl)
        ctrl._publish_mqtt = lambda *a, **kw: True

        ok = ctrl.rf_transmit(8100072, zone="basement_light", action="on", delay=354)
        assert ok is False
        assert ctrl.last_rf_tx_result["tx_ok"] is False
        assert ctrl.last_rf_tx_result["delivery_status"] == "timeout_unknown"

    def test_ignores_ack_from_wrong_node_and_wrong_req_id(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        self._enable_mqtt(ctrl)

        def fake_publish(topic, payload, qos=1, retain=False):
            req_id = payload["req_id"]
            # ACK від чужого вузла (D1 Mini)
            threading.Timer(0.02, lambda: ctrl._handle_mqtt_message(
                "smartgarage/esp32/ack",
                json.dumps({"v": 1, "node": "esp8266_basement", "req_id": req_id, "status": "ok"}),
            )).start()
            # ACK з неправильним req_id
            threading.Timer(0.04, lambda: ctrl._handle_mqtt_message(
                "smartgarage/esp32/ack",
                json.dumps({"v": 1, "node": "esp32", "req_id": "wrong-id", "status": "ok"}),
            )).start()
            return True

        ctrl._publish_mqtt = fake_publish
        ok = ctrl.rf_transmit(8100072, zone="basement_light", action="on")
        assert ok is False
        assert ctrl.last_rf_tx_result["delivery_status"] == "timeout_unknown"

    def test_control_zone_does_not_update_relay_state_on_failure(self, tmp_path):
        ctrl = _make_controller(tmp_path)
        self._enable_mqtt(ctrl)
        ctrl._publish_mqtt = lambda *a, **kw: False
        ctrl.rf_manager.set_relay("r_test", "basement_light", "Test", 8100072, 8100072)
        ok = ctrl.control_zone("basement_light", "on")
        assert ok is False
        assert ctrl.rf_manager.get_relay("r_test")["last_action"] is None


class TestToggleRelaySemantics:
    def test_identical_on_off_codes_flagged_as_toggle_with_warning(self, tmp_path):
        mgr = RfManager(config_path=tmp_path / "rf_mappings.json")
        mgr.set_relay("relay_b", "basement_light", "Підвал: Світло", 8100072, 8100072)
        relay = mgr.get_relay("relay_b")
        assert relay["control_mode"] == "toggle"
        assert relay["has_feedback"] is False
        assert relay["relay_state_confirmed"] is False
        warnings = mgr.get_config_warnings()
        assert any("toggle" in w.lower() and "basement_light" in w for w in warnings)


class TestCameraFailClosedAndConcurrency:
    def test_camera_endpoints_disabled_by_default(self, monkeypatch):
        import server.webapp as webapp_mod

        monkeypatch.delenv("CAMERA_ACCESS_TOKEN", raising=False)
        monkeypatch.delenv("REQUIRE_PIN", raising=False)
        webapp_mod.app.config["STRICT_AUTH"] = False
        client = webapp_mod.app.test_client()

        for path in ("/api/camera/snapshot", "/api/camera/stream", "/camera"):
            resp = client.get(path)
            assert resp.status_code == 403, f"Expected 403 for {path}, got {resp.status_code}"

    def test_camera_token_header_required_not_query_string(self, monkeypatch):
        import server.webapp as webapp_mod

        monkeypatch.setenv("CAMERA_ACCESS_TOKEN", "secret-cam-token-test")
        client = webapp_mod.app.test_client()

        # Заборонено без токена або в query string
        assert client.get("/api/camera/snapshot").status_code == 403
        assert client.get("/api/camera/snapshot?token=secret-cam-token-test").status_code == 403

        # Дозволено лише через заголовок X-Camera-Token (GStreamer замоканий)
        fake_res = MagicMock(returncode=0, stdout=b"\xff\xd8\xff\xe0fakejpeg")
        with patch.object(webapp_mod.subprocess, "run", return_value=fake_res):
            resp = client.get("/api/camera/snapshot", headers={"X-Camera-Token": "secret-cam-token-test"})
            assert resp.status_code == 200
            assert resp.mimetype == "image/jpeg"

    def test_parallel_stream_does_not_terminate_active_stream(self, monkeypatch):
        import server.webapp as webapp_mod

        monkeypatch.setenv("CAMERA_ACCESS_TOKEN", "secret-cam-token-test")
        fake_active = MagicMock()
        fake_active.poll.return_value = None  # stream досі живий
        monkeypatch.setattr(webapp_mod, "_active_camera_proc", fake_active)

        client = webapp_mod.app.test_client()
        with patch.object(webapp_mod.subprocess, "Popen") as mock_popen:
            resp = client.get("/api/camera/stream", headers={"X-Camera-Token": "secret-cam-token-test"})
            assert resp.status_code == 409
            fake_active.terminate.assert_not_called()
            mock_popen.assert_not_called()


class TestDefaultsAndAccessibility:
    def test_env_example_matches_yaml_ai_and_tts_defaults(self):
        import yaml

        cfg = yaml.safe_load((REPO_ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
        env_ex = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        assert f"OPENROUTER_MODEL={cfg['llm']['model']}" in env_ex
        assert f"OPENROUTER_TIMEOUT={float(cfg['llm']['timeout'])}" in env_ex
        assert cfg["tts"]["provider"] == "edge"
        assert "TTS_PROVIDER=edge" in env_ex

    def test_ui_templates_have_four_zones_and_keyboard_a11y(self):
        index_html = (REPO_ROOT / "server" / "templates" / "index.html").read_text(encoding="utf-8")
        dash_html = (REPO_ROOT / "server" / "templates" / "dashboard.html").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "server" / "static" / "js" / "app.js").read_text(encoding="utf-8")

        for tid in ("ovToggleBasement", "ovToggleFan", "ovToggleKitchen", "ovToggleLivingRoom"):
            assert tid in index_html
        for tid in ("tileZoneBasementLight", "tileZoneBasementFan", "tileZoneKitchen", "tileZoneLivingRoom"):
            assert tid in dash_html
        assert "e.key === 'Enter' || e.key === ' '" in app_js
        assert "aria-selected" in app_js
