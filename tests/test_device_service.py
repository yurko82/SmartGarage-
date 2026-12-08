"""
tests/test_device_service.py — Контрактні юніт-тести для сервісу апаратного рівня DeviceService.
Використовує типізовані MagicMock(spec=...) та реальний ESP32Controller для гарантії
відповідності викликів реальним API контролерів.
"""
import threading
import unittest
from unittest.mock import MagicMock, patch

from server.devices.bluetooth_sensor import BluetoothSensorManager
from server.devices.bluetooth_speaker import BluetoothSpeakerController
from server.devices.esp32 import ESP32Controller
from server.devices.presence import PresenceManager
from server.devices.projector import ProjectorController
from server.devices.rf_manager import RfManager
from server.services.device_service import DeviceService
from server.storage.telemetry_db import TelemetryDB


class TestDeviceService(unittest.TestCase):
    def setUp(self):
        self.mock_esp32 = MagicMock(spec=ESP32Controller)
        self.mock_bt_sensors = MagicMock(spec=BluetoothSensorManager)
        self.mock_speaker = MagicMock(spec=BluetoothSpeakerController)
        self.mock_rf_manager = MagicMock(spec=RfManager)
        self.mock_projector = MagicMock(spec=ProjectorController)
        self.mock_presence = MagicMock(spec=PresenceManager)
        self.mock_presence._lock = threading.RLock()
        self.mock_presence.devices = {}
        self.mock_telemetry_db = MagicMock(spec=TelemetryDB)

        self.service = DeviceService(
            esp32=self.mock_esp32,
            bt_sensors=self.mock_bt_sensors,
            speaker=self.mock_speaker,
            rf_manager=self.mock_rf_manager,
            projector=self.mock_projector,
            presence=self.mock_presence,
            telemetry_db=self.mock_telemetry_db,
        )

    def test_init_with_defaults(self):
        ds = DeviceService()
        self.assertIsNotNone(ds)

    def test_get_telemetry_from_esp32_and_ble(self):
        self.mock_esp32.get_telemetry.return_value = {
            "online": True,
            "light": True,
            "fan": False,
            "temperature": 21.5,
            "humidity": 48.0,
            "floors": {
                "floor1": {"temperature": 21.5, "humidity": 48.0, "online": True}
            },
        }
        self.mock_bt_sensors.get_telemetry.return_value = {
            "floors": {
                "basement": {"temperature": 15.0, "humidity": 65.0, "online": True}
            }
        }
        data = self.service.get_telemetry()
        self.assertTrue(data["online"])
        self.assertTrue(data["light"])
        self.assertEqual(data["temperature"], 21.5)
        self.assertEqual(data["source"], "esp32")
        self.assertIn("basement", data["floors"])
        self.mock_esp32.get_telemetry.assert_called_once()
        self.mock_bt_sensors.get_telemetry.assert_called_once()

    def test_get_telemetry_fallback_to_db(self):
        self.mock_esp32.get_telemetry.side_effect = Exception("ESP32 timeout")
        self.mock_bt_sensors.get_telemetry.return_value = {"floors": {}}
        self.mock_telemetry_db.get_latest_by_floor.return_value = {
            "floor1": {"temperature": 18.0, "humidity": 55.0, "online": False}
        }
        data = self.service.get_telemetry()
        self.assertFalse(data["online"])
        self.assertEqual(data["temperature"], 18.0)
        self.assertEqual(data["humidity"], 55.0)

    def test_trigger_door_blocked_by_policy(self):
        self.mock_esp32.door_toggle.return_value = "unknown"
        res = self.service.trigger_door()
        self.assertFalse(res)
        self.mock_esp32.door_toggle.assert_called_once()

    def test_trigger_door_esp32_unavailable(self):
        ds = DeviceService(esp32=None)
        with patch.object(ds, "_esp32", None):
            res = ds.trigger_door()
            self.assertFalse(res)

    def test_set_light_main_relay_on_and_off(self):
        self.mock_esp32.light_on.return_value = True
        self.assertTrue(self.service.set_light(True, zone="main"))
        self.mock_esp32.light_on.assert_called_once()

        self.mock_esp32.light_off.return_value = False
        self.mock_esp32.last_command_ok = True
        self.assertTrue(self.service.set_light(False, zone="main"))
        self.mock_esp32.light_off.assert_called_once()

    def test_set_light_main_relay_off_fails_when_esp_offline(self):
        self.mock_esp32.light_off.return_value = False
        self.mock_esp32.last_command_ok = False
        self.assertFalse(self.service.set_light(False, zone="main"))

    def test_set_light_rf_zone_floor2_and_basement(self):
        self.mock_esp32.control_zone.return_value = True
        self.assertTrue(self.service.set_light(True, zone="floor2"))
        self.mock_esp32.control_zone.assert_called_with("floor2_light", "on")

        self.assertTrue(self.service.set_light(False, zone="підвал"))
        self.mock_esp32.control_zone.assert_called_with("basement_light", "off")

    def test_set_fan_on_off_and_failure(self):
        self.mock_esp32.fan_on.return_value = True
        self.assertTrue(self.service.set_fan(True))
        self.mock_esp32.fan_on.assert_called_once()

        self.mock_esp32.fan_off.return_value = False
        self.mock_esp32.last_command_ok = True
        self.assertTrue(self.service.set_fan(False))
        self.mock_esp32.fan_off.assert_called_once()

        self.mock_esp32.fan_off.side_effect = Exception("GPIO error")
        self.assertFalse(self.service.set_fan(False))

    def test_send_rf_code_via_esp32_transmit(self):
        self.mock_esp32.rf_transmit.return_value = True
        res = self.service.send_rf_code(0x123456, protocol=1)
        self.assertTrue(res)
        self.mock_esp32.rf_transmit.assert_called_with(0x123456, protocol=1)

    def test_get_rf_diagnostics_success_and_error(self):
        self.mock_esp32.get_rf_diagnostics.return_value = {
            "status": "ok",
            "marc": 13,
            "rssi": -65,
            "ver": "0x14",
        }
        diag = self.service.get_rf_diagnostics()
        self.assertEqual(diag["marc"], 13)
        self.assertEqual(diag["rssi"], -65)

        self.mock_esp32.get_rf_diagnostics.side_effect = Exception("I/O error")
        diag_err = self.service.get_rf_diagnostics()
        self.assertEqual(diag_err["status"], "error")

    def test_scan_ble(self):
        self.mock_esp32.scan_ble.return_value = [
            {"mac": "00:11:22:33:44:99", "name": "Guest Phone", "rssi": -70}
        ]
        devices = self.service.scan_ble(duration=5)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["mac"], "00:11:22:33:44:99")

    def test_speaker_play_jbl_file_and_jxbt_stream(self):
        self.mock_speaker.switch_speaker.return_value = True
        self.mock_speaker.play_file.return_value = True
        res = self.service.speaker_play("track.mp3", device="jbl", title="Track")
        self.assertTrue(res)
        self.mock_speaker.switch_speaker.assert_called_with("garage")
        self.mock_speaker.play_file.assert_called_with("track.mp3", track_title="Track")

        self.mock_speaker.play_stream.return_value = True
        res2 = self.service.speaker_play("https://stream.example/roks", device="floor1", title="Radio ROKS")
        self.assertTrue(res2)
        self.mock_speaker.switch_speaker.assert_called_with("floor1")
        self.mock_speaker.play_stream.assert_called_with("https://stream.example/roks", track_title="Radio ROKS")

    def test_speaker_play_fails_if_switch_fails(self):
        self.mock_speaker.switch_speaker.return_value = False
        res = self.service.speaker_play("https://stream.example/roks", device="jxbt", title="Radio ROKS")
        self.assertFalse(res)
        self.mock_speaker.play_stream.assert_not_called()

    def test_speaker_stop(self):
        self.mock_speaker.stop.return_value = True
        res = self.service.speaker_stop()
        self.assertTrue(res)
        self.mock_speaker.stop.assert_called_once()

    def test_get_presence_status(self):
        self.mock_presence.devices = {"owner_phone": {"name": "Власник", "status": "home"}}
        status = self.service.get_presence_status()
        self.assertEqual(status["status"], "active")
        self.assertEqual(status["total_devices"], 1)

    def test_projector_control_real_methods(self):
        self.mock_projector.is_reachable.return_value = True
        self.mock_projector.send_rest_command.return_value = True
        self.mock_projector.stop_video.return_value = True

        self.assertTrue(self.service.projector_control("on"))
        self.assertTrue(self.service.projector_control("status"))
        self.assertTrue(self.service.projector_control("off"))
        self.mock_projector.stop_mirroring.assert_called()
        self.mock_projector.stop_video.assert_called()
        self.mock_projector.send_rest_command.assert_called_with("POWER")
        self.assertTrue(self.service.projector_control("toggle"))
        self.assertFalse(self.service.projector_control("invalid_action"))

    def test_with_real_esp32_controller_mock_and_offline_http(self):
        esp_mock = ESP32Controller(mode="mock")
        try:
            ds = DeviceService(esp32=esp_mock)
            self.assertTrue(ds.set_light(True))
            self.assertTrue(esp_mock.state["light"])
            self.assertTrue(ds.set_light(False))
            self.assertFalse(esp_mock.state["light"])
            self.assertFalse(ds.trigger_door())
        finally:
            esp_mock.close()

        esp_http = ESP32Controller(host="127.0.0.1", port=1, mode="http")
        try:
            esp_http.state["light"] = False
            ds_http = DeviceService(esp32=esp_http)
            with patch.object(esp_http, "_send_request", return_value=None):
                self.assertFalse(ds_http.set_light(True))
                self.assertFalse(esp_http.state["light"])
                esp_http.state["light"] = True
                self.assertFalse(ds_http.set_light(False))
                self.assertTrue(esp_http.state["light"])
        finally:
            esp_http.close()

    def test_garage_core_has_device_service(self):
        from server.core.core import SmartGarage
        garage = SmartGarage()
        self.assertTrue(hasattr(garage, "device_service"))
        self.assertIsInstance(garage.device_service, DeviceService)


if __name__ == "__main__":
    unittest.main()
