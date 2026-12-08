"""
server/services/device_service.py — Єдиний фасад апаратного рівня (DeviceService)
Централізує взаємодію з фізичними пристроями: ESP32, BLE-сенсорами, RF 433 МГц,
подвійною аудіосистемою (JBL + JX-BT), проєктором та системою присутності.
"""
import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("DeviceService")


class DeviceService:
    """Єдиний сервіс доступу до апаратного забезпечення гаража."""

    def __init__(
        self,
        esp32=None,
        bt_sensors=None,
        speaker=None,
        rf_manager=None,
        projector=None,
        presence=None,
        telemetry_db=None,
    ):
        self._esp32 = esp32
        self._bt_sensors = bt_sensors
        self._speaker = speaker
        self._rf_manager = rf_manager
        self._projector = projector
        self._presence = presence
        self._telemetry_db = telemetry_db

    # --- Ледачі властивості для підсистем ---

    @property
    def esp32(self):
        if self._esp32 is None:
            try:
                from server.devices.esp32 import ESP32Controller
                self._esp32 = ESP32Controller()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати ESP32Controller: {e}")
        return self._esp32

    @property
    def bt_sensors(self):
        if self._bt_sensors is None:
            try:
                from server.devices.bluetooth_sensor import BluetoothSensorManager
                self._bt_sensors = BluetoothSensorManager(telemetry_db=self.telemetry_db)
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати BluetoothSensorManager: {e}")
        return self._bt_sensors

    @property
    def speaker(self):
        if self._speaker is None:
            try:
                from server.devices.bluetooth_speaker import BluetoothSpeakerController
                self._speaker = BluetoothSpeakerController()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати BluetoothSpeakerController: {e}")
        return self._speaker

    @property
    def rf_manager(self):
        if self._rf_manager is None:
            try:
                from server.devices.rf_manager import RfManager
                self._rf_manager = RfManager()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати RfManager: {e}")
        return self._rf_manager

    @property
    def projector(self):
        if self._projector is None:
            try:
                from server.devices.projector import ProjectorController
                self._projector = ProjectorController()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати ProjectorController: {e}")
        return self._projector

    @property
    def presence(self):
        if self._presence is None:
            try:
                from server.devices.presence import PresenceManager
                self._presence = PresenceManager()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати PresenceManager: {e}")
        return self._presence

    @property
    def telemetry_db(self):
        if self._telemetry_db is None:
            try:
                from server.storage.telemetry_db import TelemetryDB
                self._telemetry_db = TelemetryDB()
            except Exception as e:
                logger.error(f"Не вдалося ініціалізувати TelemetryDB: {e}")
        return self._telemetry_db

    # --- Публічне API апаратного рівня ---

    def get_telemetry(self) -> dict[str, Any]:
        """Отримати зведену телеметрію з ESP32, BLE-датчиків та локальної бази даних."""
        result: dict[str, Any] = {
            "online": False,
            "light": False,
            "fan": False,
            "temperature": None,
            "humidity": None,
            "floors": {},
            "source": "fallback",
        }

        # 1. Отримання актуального стану та телеметрії від ESP32
        if self.esp32:
            try:
                esp_data = self.esp32.get_telemetry()
                if esp_data and isinstance(esp_data, dict):
                    result.update(esp_data)
                    result["online"] = bool(esp_data.get("online", False))
                    result["source"] = "esp32" if result["online"] else "esp32_cached"
            except Exception as e:
                logger.warning(f"Помилка опитування ESP32: {e}")

        # 2. Доповнення/оновлення даними BLE датчиків, якщо доступні
        if self.bt_sensors:
            try:
                ble_telemetry = self.bt_sensors.get_telemetry()
                sensor_floors = ble_telemetry.get("floors", {}) if isinstance(ble_telemetry, dict) else {}
                if isinstance(sensor_floors, dict):
                    if "floors" not in result or not isinstance(result["floors"], dict):
                        result["floors"] = {}
                    for k, v in sensor_floors.items():
                        if isinstance(v, dict) and (k not in result["floors"] or not result["floors"][k].get("online")):
                            result["floors"][k] = v
            except Exception as e:
                logger.debug(f"Помилка отримання даних BluetoothSensorManager: {e}")

        # 3. Fallback до останніх записів у TelemetryDB, якщо показники температури відсутні
        if result.get("temperature") is None and self.telemetry_db:
            try:
                latest = self.telemetry_db.get_latest_by_floor()
                if latest:
                    if "floors" not in result or not isinstance(result["floors"], dict):
                        result["floors"] = {}
                    for floor_key, rec in latest.items():
                        if floor_key not in result["floors"]:
                            result["floors"][floor_key] = rec
                    if "floor1" in latest and latest["floor1"].get("temperature") is not None:
                        result["temperature"] = latest["floor1"]["temperature"]
                        result["humidity"] = latest["floor1"].get("humidity")
            except Exception as e:
                logger.debug(f"Помилка читання TelemetryDB fallback: {e}")

        return result

    def trigger_door(self) -> bool:
        """Керування воротами заблоковано політикою безпеки (привід не встановлений)."""
        logger.warning("Керування воротами вимкнено: привід не встановлений")
        if self.esp32:
            try:
                self.esp32.door_toggle()
            except Exception as e:
                logger.error(f"Помилка логування блокування воріт: {e}")
        return False

    def set_light(self, state: bool, zone: str = "main") -> bool:
        """Керування освітленням (основна зона через реле ESP32 або RF-зони 433 МГц)."""
        if not self.esp32:
            return False

        zone_lower = (zone or "main").lower().strip()
        zone_aliases = {
            "floor2": "floor2_light",
            "2nd_floor": "floor2_light",
            "2-й поверх": "floor2_light",
            "floor2_light": "floor2_light",
            "basement": "basement_light",
            "підвал": "basement_light",
            "basement_light": "basement_light",
            "floor2_kitchen": "floor2_kitchen",
            "kitchen": "floor2_kitchen",
            "floor2_living_room": "floor2_living_room",
            "living_room": "floor2_living_room",
            "all": "all",
            "all_lights": "all",
        }

        if zone_lower in zone_aliases:
            target_zone = zone_aliases[zone_lower]
            try:
                return bool(self.esp32.control_zone(target_zone, "on" if state else "off"))
            except Exception as e:
                logger.error(f"Помилка керування зоною '{target_zone}': {e}")
                return False

        # Основна зона (main relay на ESP32)
        try:
            if state:
                return bool(self.esp32.light_on())
            self.esp32.light_off()
            last_ok = getattr(self.esp32, "last_command_ok", None)
            if isinstance(last_ok, bool):
                return last_ok
            return True
        except Exception as e:
            logger.error(f"Помилка керування світлом: {e}")
            return False

    def set_fan(self, state: bool) -> bool:
        """Керування витяжним вентилятором гаража."""
        if not self.esp32:
            return False
        try:
            if state:
                return bool(self.esp32.fan_on())
            self.esp32.fan_off()
            last_ok = getattr(self.esp32, "last_command_ok", None)
            if isinstance(last_ok, bool):
                return last_ok
            return True
        except Exception as e:
            logger.error(f"Помилка керування вентилятором: {e}")
            return False

    def send_rf_code(self, code: int, protocol: int = 1) -> bool:
        """Відправити довільний 24-бітний радіокод 433 МГц."""
        if not self.esp32:
            return False
        try:
            return bool(self.esp32.rf_transmit(code, protocol=protocol))
        except Exception as e:
            logger.error(f"Помилка передачі RF-коду: {e}")
            return False

    def get_rf_diagnostics(self) -> dict[str, Any]:
        """Отримати діагностику радіотракту CC1101 (MARC стан, RSSI, версія чіпа)."""
        if self.esp32:
            try:
                diag = self.esp32.get_rf_diagnostics()
                if diag and isinstance(diag, dict):
                    return diag
            except Exception as e:
                logger.warning(f"Помилка отримання RF-діагностики: {e}")
        return {"status": "error", "error": "ESP32 CC1101 unavailable"}

    def scan_ble(self, duration: int = 15, only_new: bool = True) -> list[dict[str, Any]]:
        """Сканування BLE пристроїв у зоні гаража з фільтрацією прив'язаної інфраструктури."""
        if self.esp32:
            try:
                res = self.esp32.scan_ble(duration=duration)
                if isinstance(res, list):
                    return res
                if isinstance(res, dict) and "devices" in res:
                    return res["devices"]
            except Exception as e:
                logger.warning(f"Помилка сканування BLE через ESP32: {e}")
        return []

    def speaker_play(self, source: str, device: str = "jbl", title: str = "") -> bool:
        """Відтворення аудіо на вибраній колонці ('jbl' — гараж, 'jxbt' / 'floor1' — 1-й поверх)."""
        if not self.speaker:
            logger.error("Підсистема динаміків недоступна")
            return False
        try:
            dev_target = (device or "jbl").lower().strip()
            if dev_target in ("jxbt", "jx-bt", "floor1", "1-й поверх"):
                target_speaker = "floor1"
            elif dev_target in ("jbl", "garage", "гараж"):
                target_speaker = "garage"
            else:
                target_speaker = device

            if not self.speaker.switch_speaker(target_speaker):
                return False

            if source.startswith(("http://", "https://")):
                return bool(self.speaker.play_stream(source, track_title=title or None))
            return bool(self.speaker.play_file(source, track_title=title or None))
        except Exception as e:
            logger.error(f"Помилка відтворення аудіо: {e}")
            return False

    def speaker_stop(self, device: str | None = None) -> bool:
        """Зупинити відтворення на колонках."""
        if not self.speaker:
            return False
        try:
            return bool(self.speaker.stop())
        except Exception as e:
            logger.error(f"Помилка зупинки аудіо: {e}")
            return False

    def get_presence_status(self) -> dict[str, Any]:
        """Отримати поточний статус присутності власника, сім'ї та гостей."""
        if not self.presence:
            return {"status": "unavailable", "devices": {}}
        try:
            with self.presence._lock:
                return {
                    "status": "active",
                    "devices": dict(self.presence.devices),
                    "total_devices": len(self.presence.devices),
                }
        except Exception as e:
            logger.error(f"Помилка читання статусу присутності: {e}")
            return {"status": "error", "error": str(e), "devices": {}}

    def projector_control(self, action: str) -> bool:
        """Керування проєктором гаража (on, off, power_off, toggle, status, mirror_stop)."""
        if not self.projector:
            return False
        try:
            act = (action or "").lower().strip()
            if act == "on":
                return bool(self.projector.is_reachable() or self.projector.send_rest_command("POWER"))
            elif act in ("off", "power_off"):
                self.projector.stop_mirroring()
                self.projector.stop_video()
                return bool(self.projector.send_rest_command("POWER"))
            elif act == "toggle":
                return bool(self.projector.send_rest_command("POWER"))
            elif act == "status":
                return bool(self.projector.is_reachable())
            elif act == "mirror_stop":
                self.projector.stop_mirroring()
                return bool(self.projector.stop_video())
            return False
        except Exception as e:
            logger.error(f"Помилка керування проєктором: {e}")
            return False
