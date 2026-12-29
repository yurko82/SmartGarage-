import json
import logging
import math
import os
import re
import socket
import threading
import time
import urllib.request
import uuid
import zlib
from collections import deque
from typing import Any, Dict, List, Optional

from server.config import config
from server.sensors.freshness import (
    SENSOR_FRESHNESS_THRESHOLD_SECONDS,
    SOURCE_ESP32_BRIDGE,
    format_iso_timestamp,
    format_relative_time_ua,
)

logger = logging.getLogger(__name__)

serial: Any
try:
    import serial as _serial_mod
    serial = _serial_mod
except ImportError:
    serial = None

paho_mqtt: Any
try:
    import paho.mqtt.client as _paho_mqtt
    paho_mqtt = _paho_mqtt
    MQTT_AVAILABLE = True
except ImportError:
    paho_mqtt = None
    MQTT_AVAILABLE = False


def validate_telemetry_payload(data: Any) -> tuple[bool, str | None]:
    """
    Спільна валідація діапазонів та структури телеметрії ESP32 (для HTTP та MQTT).
    Повертає (True, None) при успіху або (False, текст_помилки_українською).
    """
    if not isinstance(data, dict):
        return False, "Некоректний формат JSON"

    def _check_num(val: Any, low: float, high: float, label: str, range_msg: str) -> str | None:
        if val is None or isinstance(val, bool):
            if isinstance(val, bool):
                return f"Некоректне значення {label}"
            return None
        try:
            fval = float(val)
        except (ValueError, TypeError):
            return f"Некоректне значення {label}"
        if not math.isfinite(fval) or not (low <= fval <= high):
            return range_msg
        return None

    err = _check_num(data.get("temperature"), -50.0, 100.0, "температури", "Температура поза допустимим діапазоном (-50..100°C)")
    if err:
        return False, err

    err = _check_num(data.get("humidity"), 0.0, 100.0, "вологості", "Вологість поза допустимим діапазоном (0..100%)")
    if err:
        return False, err

    err = _check_num(data.get("battery"), 0.0, 100.0, "рівня батареї", "Рівень батареї поза допустимим діапазоном (0..100%)")
    if err:
        return False, err

    if "floors" in data and data["floors"] is not None:
        floors = data["floors"]
        if not isinstance(floors, dict):
            return False, "Поле floors має бути словником (dict)"
        for fk, fval in floors.items():
            if not isinstance(fval, dict):
                return False, f"Некоректний формат даних для {fk}"
            err = _check_num(fval.get("temperature"), -50.0, 100.0, f"температури для {fk}", f"Температура для {fk} поза допустимим діапазоном")
            if err:
                return False, err
            err = _check_num(fval.get("humidity"), 0.0, 100.0, f"вологості для {fk}", f"Вологість для {fk} поза допустимим діапазоном")
            if err:
                return False, err
            err = _check_num(fval.get("battery"), 0.0, 100.0, f"батареї для {fk}", f"Батарея для {fk} поза допустимим діапазоном")
            if err:
                return False, err

    return True, None


def format_relative_time(ts: float | None) -> str:
    """Форматування відносного часу українською мовою."""
    if not ts:
        return "Ніколи"
    diff = max(0, int(time.time() - ts))
    if diff < 5:
        return "щойно"
    if diff < 60:
        return f"{diff} с тому"
    if diff < 3600:
        m = diff // 60
        return f"{m} хв тому"
    if diff < 86400:
        h = diff // 3600
        m = (diff % 3600) // 60
        return f"{h} год {m} хв тому" if m else f"{h} год тому"
    d = diff // 86400
    return f"{d} д тому"


def is_interface_up(ifname: str | None) -> bool:
    """Перевірка чи мережевий інтерфейс активний та має статус UP."""
    if not ifname:
        return False
    try:
        with open(f"/sys/class/net/{ifname}/operstate") as f:
            return f.read().strip() == "up"
    except Exception:
        return False


class ESP32Controller:
    """
    Контролер обладнання ESP32 / ESP32-S3 для Smart Garage.
    Підтримує багатоканальний зв'язок: Wi-Fi HTTP API, MQTT (LWT), USB Serial.
    Веде журнал активності, відстежує стан підключення та реальні часові мітки опитування BLE-датчиків.
    """

    def __init__(self, host=None, port=None, serial_port=None, baudrate=115200, mode=None, api_key=None):
        cfg = config.get("esp32", {}) if isinstance(config, dict) else {}
        self.host = host or cfg.get("host", "192.168.100.114")
        self.port = port or cfg.get("port", 80)
        self.api_key: str | None = api_key or cfg.get("api_key")

        raw_iface = cfg.get("interface")
        self.interface = raw_iface if is_interface_up(raw_iface) else None

        self.serial_port_name = serial_port or cfg.get("serial_port", "/dev/ttyACM0")
        self.baudrate = baudrate or cfg.get("baudrate", 115200)
        self.mode = mode or ("mock" if os.environ.get("TESTING") else cfg.get("mode", "auto"))

        self._lock = threading.RLock()
        self._ack_lock = threading.Lock()
        self._ack_events: dict[str, threading.Event] = {}
        self._ack_results: dict[str, dict[str, Any]] = {}
        self.desired_state: dict[str, Any] = {"light": False, "fan": False}
        self.pending_commands: dict[str, dict[str, Any]] = {}
        self._serial = None
        self._running = True
        self._reader_thread = None
        self._network_thread = None
        self._mqtt_client = None
        self._mqtt_thread = None
        self._esp32_mqtt_online: bool | None = None
        self._active_scan_devices: dict[str, dict[str, Any]] = {}
        self.last_ble_scan_results: list[dict[str, Any]] | None = None
        self.last_ping_ms: float | None = None
        self._rf_tx_event = threading.Event()
        self.last_rf_tx_result: dict[str, Any] | None = None
        self.last_command_ok: bool = True
        self.on_telemetry_callback: Any = None
        self.mqtt_topic_prefix = "smartgarage"

        # Журнал активності та статистика
        self.activity_logs: deque[dict[str, Any]] = deque(maxlen=200)
        self.stats: dict[str, Any] = {
            "polls_total": 0,
            "polls_success": 0,
            "polls_failed": 0,
            "last_poll_time": None,
            "last_successful_poll": None,
        }

        # Розділений стан незалежних MQTT-вузлів (не змішує D1 Mini з ESP32)
        self.nodes: dict[str, dict[str, Any]] = {
            "esp32": {
                "online": False,
                "transport": "none",
                "wifi_ip": self.host,
                "wifi_rssi": None,
                "uptime_sec": None,
                "last_seen": None,
            },
            "esp8266_basement": {
                "online": False,
                "transport": "none",
                "wifi_ip": None,
                "wifi_rssi": None,
                "uptime_sec": None,
                "last_seen": None,
                "basement_light": None,
                "basement_light_raw": None,
                "basement_light_relay": None,
                "basement_light_mode": None,
                "basement_motion": None,
            },
        }
        self._rf_ack_timeout_sec: float = 2.5

        # Стан пристрою
        self.state: dict[str, Any] = {
            "online": False,
            "light": False,
            "fan": False,
            "relays_installed": False,
            "temperature": None,
            "humidity": None,
            "car_present": False,
            "distance_cm": 240,
            "motion_detected": False,
            "transport": "none",
            "last_seen": None,
            "wifi_ip": self.host,
            "floors": {},
            "desired": dict(self.desired_state),
            "pending": {},
            "ack_status": "idle",
        }

        # Початковий запис у журнал
        self.log_event(
            "connection",
            "info",
            "Ініціалізація контролера ESP32",
            f"Налаштовано хост {self.host}:{self.port}, інтерфейс: {self.interface or 'авто (ОС)'}"
        )

        # Менеджер 433 МГц радіосигналів, зон освітлення та дедуплікації
        from server.devices.rf_manager import RfManager
        self.rf_manager = RfManager()

        # Старт послідовного порту (якщо налаштовано)
        if self.mode in ("auto", "serial") and serial is not None and not os.environ.get("TESTING"):
            self._start_serial_reader()

        # Старт фонового опитування мережі
        if self.mode in ("auto", "network", "http") and not os.environ.get("TESTING"):
            self._start_network_worker()

        # Старт фонового MQTT клієнта для швидкого відстеження LWT статусу
        if MQTT_AVAILABLE and not os.environ.get("TESTING"):
            self._start_mqtt_worker()

    def log_event(self, event_type: str, status: str, title: str, message: str, details: dict | None = None):
        """Додати подію до кільцевого буфера журналу ESP32."""
        with self._lock:
            now = time.time()
            entry = {
                "id": str(uuid.uuid4())[:8],
                "timestamp": now,
                "time": time.strftime("%H:%M:%S", time.localtime(now)),
                "date": time.strftime("%d.%m.%Y", time.localtime(now)),
                "type": event_type,       # "sensor_read" | "connection" | "command" | "telemetry" | "error"
                "status": status,         # "success" | "error" | "warning" | "info"
                "title": title,
                "message": message,
                "details": details or {}
            }
            self.activity_logs.append(entry)
            if event_type == "rf" or status in ("warning", "error"):
                logger.info("[%s] %s: %s", event_type.upper(), title, message)

    def _handle_rf_rx_payload(self, topic: str, payload: str, source_node: str = "esp32") -> dict[str, Any]:
        """Валідує й передає вхідний 433 МГц RX payload (включно з 20/22/24/32-бітними кодами) у RfManager."""
        if not payload:
            self.log_event("rf", "warning", "Порожній RF RX payload", f"Топік: {topic}", {"topic": topic, "node": source_node})
            return {"status": "rejected", "reason": "empty_payload"}
        try:
            rf_data = json.loads(payload)
        except Exception as e:
            self.log_event("rf", "warning", "Некоректний JSON у RF RX", f"Топік: {topic}: {e}", {"topic": topic, "node": source_node})
            return {"status": "rejected", "reason": "invalid_json"}
        if not isinstance(rf_data, dict):
            return {"status": "rejected", "reason": "payload_not_object"}

        try:
            code = int(rf_data.get("code", 0))
            bits = int(rf_data.get("bit_length", rf_data.get("bits", 0)))
            proto = int(rf_data.get("protocol", rf_data.get("proto", 1)))
            delay = int(rf_data.get("pulse_length", rf_data.get("delay", 0)))
        except (TypeError, ValueError):
            self.log_event("rf", "warning", "Некоректні числові поля RF RX", f"Топік: {topic}", {"topic": topic, "node": source_node})
            return {"status": "rejected", "reason": "invalid_fields"}

        if code <= 0 or bits <= 0 or delay < 0:
            self.log_event("rf", "warning", "Відхилено некоректний RF RX сигнал", f"code={code}, bits={bits}, delay={delay}", {"topic": topic, "node": source_node})
            return {"status": "rejected", "reason": "out_of_range"}

        if not (hasattr(self, "rf_manager") and self.rf_manager):
            return {"status": "ignored", "reason": "no_rf_manager"}

        hex_val = rf_data.get("hex") or hex(code).upper().replace("X", "x")
        rf_info = {
            "code": code,
            "hex": hex_val,
            "bits": bits,
            "bit_length": bits,
            "protocol": proto,
            "delay": delay if delay > 0 else 320,
            "pulse_length": delay if delay > 0 else 320,
            "timestamp": time.time(),
            "mode": "mqtt",
            "node": rf_data.get("node") or source_node,
        }
        with self._lock:
            self.state["last_rf_sniffed"] = rf_info
        res = self.rf_manager.process_rf_event(rf_info, callback_zone_off=self.light_off_zone)
        log_msg = f"Код: {code} ({hex_val}) | Біти: {bits} | Протокол: {proto} | Затримка: {rf_info['delay']} мкс | Вузол: {rf_info['node']}"
        if res.get("status") == "executed":
            self.log_event("rf", "success", f"💡 Вимкнено {res.get('zone')} за RF-кнопкою (MQTT)!", log_msg, rf_info)
        elif res.get("status") == "learning":
            self.log_event("rf", "info", "📡 Захоплено сигнал у режимі навчання (MQTT)", log_msg, rf_info)
        elif res.get("status") != "deduplicated":
            self.log_event("rf", "info", "📡 Перехоплено 433 МГц радіосигнал (MQTT)", log_msg, rf_info)
        return res

    def _merge_basement_telemetry(self, data: dict[str, Any]) -> None:
        """Оновлює лише стан вузла esp8266_basement і безпечно домішує поверх basement без втрати інших поверхів."""
        now = time.time()
        with self._lock:
            node = self.nodes.setdefault("esp8266_basement", {})
            node["online"] = True
            node["transport"] = "mqtt"
            node["last_seen"] = now
            for field in (
                "wifi_ip",
                "wifi_rssi",
                "uptime_sec",
                "basement_light",
                "basement_light_raw",
                "basement_light_relay",
                "basement_light_mode",
                "basement_motion",
                "basement_motion_timeout_sec",
            ):
                if field in data and data[field] is not None:
                    node[field] = data[field]
            self.state["nodes"] = {k: dict(v) for k, v in self.nodes.items()}

            # Домішуємо дані підвального датчика лише якщо вони валідні й не затирають інші поверхи
            floors_in = data.get("floors")
            if isinstance(floors_in, dict) and isinstance(floors_in.get("basement"), dict):
                fb = floors_in["basement"]
                if fb.get("online") and fb.get("temperature") is not None:
                    floors = self.state.setdefault("floors", {})
                    existing = dict(floors.get("basement") or {})
                    existing.update({k: v for k, v in fb.items() if v is not None})
                    floors["basement"] = existing

    def _handle_mqtt_message(self, topic: str, payload: str, topic_prefix: str | None = None) -> None:
        """Обробка вхідного MQTT-повідомлення з чітким розділенням вузлів ESP32 та ESP8266 Basement."""
        prefix = topic_prefix or self.mqtt_topic_prefix or "smartgarage"
        try:
            payload = (payload or "").strip()
            # --- 1. Окремий namespace вузла підвалу: {prefix}/esp8266_basement/* ---
            if topic == f"{prefix}/esp8266_basement/status":
                is_online = (payload.lower() == "online")
                with self._lock:
                    node = self.nodes.setdefault("esp8266_basement", {})
                    was_online = bool(node.get("online", False))
                    node["online"] = is_online
                    if is_online:
                        node["transport"] = "mqtt"
                        node["last_seen"] = time.time()
                    elif node.get("transport") == "mqtt":
                        node["transport"] = "none"
                    self.state["nodes"] = {k: dict(v) for k, v in self.nodes.items()}
                if is_online and not was_online:
                    self.log_event("connection", "success", "ESP8266 Basement онлайн (MQTT)", "Вузол підвалу підключився", {"topic": topic})
                elif not is_online and was_online:
                    self.log_event("connection", "warning", "ESP8266 Basement офлайн (MQTT LWT)", "Втрачено зв'язок з вузлом підвалу", {"topic": topic})
            elif topic == f"{prefix}/esp8266_basement/telemetry":
                data = json.loads(payload)
                if isinstance(data, dict):
                    self._merge_basement_telemetry(data)
            elif topic == f"{prefix}/esp8266_basement/rf/rx":
                self._handle_rf_rx_payload(topic, payload, source_node="esp8266_basement")
            elif topic == f"{prefix}/esp8266_basement/ack":
                # ACK вузла підвалу зберігається лише для esp8266_basement і НЕ підтверджує команди ESP32 RF TX
                try:
                    ack_data = json.loads(payload)
                    if isinstance(ack_data, dict):
                        with self._lock:
                            node = self.nodes.setdefault("esp8266_basement", {})
                            node["last_ack"] = ack_data
                            self.state["nodes"] = {k: dict(v) for k, v in self.nodes.items()}
                except Exception as e:
                    logger.debug("Error handling esp8266_basement ACK: %s", e)
            # --- 2. Основний вузол ESP32: {prefix}/esp32/* ---
            elif topic == f"{prefix}/esp32/status":
                is_online = (payload.lower() == "online")
                self._esp32_mqtt_online = is_online
                with self._lock:
                    was_online = self.state.get("online", False)
                    node = self.nodes.setdefault("esp32", {})
                    node["online"] = is_online
                    if is_online:
                        node["transport"] = "mqtt"
                        node["last_seen"] = time.time()
                    elif node.get("transport") == "mqtt":
                        node["transport"] = "none"
                    self.state["nodes"] = {k: dict(v) for k, v in self.nodes.items()}
                    # Не вимикаємо статус, якщо контролер активно працює через USB Serial
                    if not is_online and (self._serial and self._serial.is_open):
                        pass
                    else:
                        self.state["online"] = is_online
                        if is_online:
                            self.state["transport"] = "mqtt"
                            self.state["last_seen"] = time.time()
                        elif self.state.get("transport") == "mqtt":
                            self.state["transport"] = "none"
                if is_online and not was_online:
                    self.log_event("connection", "success", "ESP32 онлайн (MQTT)", "Контролер підключився до MQTT брокера", {"topic": topic})
                elif not is_online and was_online and not (self._serial and self._serial.is_open):
                    self.log_event("connection", "warning", "ESP32 офлайн (MQTT LWT)", "Брокер зафіксував втрату зв'язку з ESP32", {"topic": topic})
            elif topic == f"{prefix}/esp32/telemetry":
                data = json.loads(payload)
                if isinstance(data, dict):
                    # Захист від старого/чужого payload вузла підвалу, якщо він випадково потрапив у спільний топік
                    if str(data.get("node") or "").strip().lower() == "esp8266_basement":
                        self._merge_basement_telemetry(data)
                        return
                    self._esp32_mqtt_online = True
                    with self._lock:
                        node = self.nodes.setdefault("esp32", {})
                        node["online"] = True
                        node["transport"] = "mqtt"
                        node["last_seen"] = time.time()
                        for f in ("wifi_ip", "wifi_rssi", "uptime_sec"):
                            if f in data and data[f] is not None:
                                node[f] = data[f]
                        self.state["nodes"] = {k: dict(v) for k, v in self.nodes.items()}
                    self.update_from_webhook(data, transport="mqtt")
            elif topic in (f"{prefix}/rf/rx", f"{prefix}/esp32/rf/event"):
                self._handle_rf_rx_payload(topic, payload, source_node="esp32")
            elif topic == f"{prefix}/esp32/ack":
                try:
                    ack_data = json.loads(payload)
                    if not isinstance(ack_data, dict):
                        return
                    # Відхиляємо ACK від чужого вузла (напр., esp8266_basement)
                    ack_node = str(ack_data.get("node") or "esp32").strip().lower()
                    if ack_node not in ("", "esp32"):
                        logger.warning("Ignoring ACK from unexpected node '%s' on esp32/ack topic", ack_node)
                        return
                    req_id = str(ack_data.get("req_id", "")).strip()
                    if req_id:
                        with self._ack_lock:
                            ev = self._ack_events.get(req_id)
                            # Ігноруємо дублікат або ACK для невідомого/простроченого req_id
                            if ev is None or req_id in self._ack_results:
                                logger.debug("Ignoring duplicate/unmatched ACK for req_id=%s", req_id)
                                return
                            self._ack_results[req_id] = ack_data
                            ev.set()
                        with self._lock:
                            if self.last_rf_tx_result and self.last_rf_tx_result.get("req_id") == req_id:
                                ack_ok = (str(ack_data.get("status") or "").lower() == "ok")
                                self.last_rf_tx_result["status"] = ack_data.get("status", "error")
                                self.last_rf_tx_result["tx_ok"] = ack_ok
                                self.last_rf_tx_result["transmitter_confirmed"] = ack_ok
                                self.last_rf_tx_result["relay_state_confirmed"] = False
                                self.pending_commands.pop(req_id, None)
                                self.state["pending"] = dict(self.pending_commands)
                                self.state["ack_status"] = ack_data.get("status", "error")
                except Exception as e:
                    logger.debug("Error handling MQTT ACK: %s", e)
            elif topic.startswith(f"{prefix}/relay/") and topic.endswith("/state"):
                parts = topic.split("/")
                if len(parts) >= 4:
                    zone = parts[2]
                    is_on = (payload.upper() in ("ON", "1", "TRUE"))
                    with self._lock:
                        if zone in ("main_light", "light", "garage_light"):
                            self.state["light"] = is_on
                        elif zone in ("basement_fan", "fan"):
                            self.state["fan"] = is_on
        except Exception as e:
            self.log_event("error", "error", "Помилка обробки повідомлення MQTT", str(e))

    def _start_mqtt_worker(self):
        """Запуск фонового MQTT підписника для моніторигу статусу ESP32."""
        try:
            mqtt_cfg = config.get("mqtt", {}) if isinstance(config, dict) else {}
            if not mqtt_cfg.get("enabled", True):
                return

            broker_host = mqtt_cfg.get("broker_host", "127.0.0.1")
            broker_port = int(mqtt_cfg.get("broker_port", 1883))
            username = mqtt_cfg.get("username", "smartgarage")
            password = os.getenv("MQTT_PASSWORD") or mqtt_cfg.get("password")
            topic_prefix = mqtt_cfg.get("topic_prefix", "smartgarage")
            self.mqtt_topic_prefix = topic_prefix

            client = paho_mqtt.Client(client_id=f"SmartGarage-ESP32Mon-{str(uuid.uuid4())[:6]}")
            if username and password:
                client.username_pw_set(username, password)

            def on_connect(cli, userdata, flags, rc):
                if rc == 0:
                    cli.subscribe(f"{topic_prefix}/esp32/status", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp32/telemetry", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp32/rf/event", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp32/ack", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp8266_basement/status", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp8266_basement/telemetry", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp8266_basement/ack", qos=1)
                    cli.subscribe(f"{topic_prefix}/esp8266_basement/rf/rx", qos=1)
                    cli.subscribe(f"{topic_prefix}/rf/rx", qos=1)
                    cli.subscribe(f"{topic_prefix}/relay/+/state", qos=1)

            def on_message(cli, userdata, msg):
                payload = msg.payload.decode("utf-8", errors="ignore").strip()
                self._handle_mqtt_message(msg.topic, payload, topic_prefix=topic_prefix)

            client.on_connect = on_connect
            client.on_message = on_message
            self._mqtt_client = client

            def _mqtt_loop():
                try:
                    client.connect(broker_host, broker_port, 60)
                    client.loop_forever()
                except Exception:
                    pass

            self._mqtt_thread = threading.Thread(target=_mqtt_loop, daemon=True, name="ESP32-MQTTMonitor")
            self._mqtt_thread.start()
        except Exception as e:
            self.log_event("error", "warning", "Не вдалося ініціалізувати MQTT монітор", str(e))

    def _can_use_mqtt(self) -> bool:
        """Чи доступний сам контролер ESP32 через MQTT-брокер (не лише локальний клієнт)."""
        if not self._mqtt_client or not self._mqtt_client.is_connected():
            return False
        if self._esp32_mqtt_online is False:
            return False
        if self.state.get("transport") == "serial" and not self._esp32_mqtt_online:
            return False
        return True

    def _publish_mqtt(self, topic: str, payload: Any, qos: int = 1, retain: bool = False) -> bool:
        """Публікація повідомлення в MQTT брокер з обробкою винятків."""
        if not self._mqtt_client or not self._mqtt_client.is_connected():
            return False
        try:
            body = json.dumps(payload) if isinstance(payload, (dict, list)) else str(payload)
            info = self._mqtt_client.publish(topic, body, qos=qos, retain=retain)
            return bool(info.rc == paho_mqtt.MQTT_ERR_SUCCESS if paho_mqtt else True)
        except Exception as e:
            logger.debug("MQTT publish error to %s: %s", topic, e)
            return False

    def _send_mqtt_command_with_ack(
        self,
        topic: str,
        payload_dict: dict[str, Any],
        target: str | None = None,
        desired_value: Any = None,
        timeout: float = 2.5,
    ) -> bool:
        """
        Надсилає MQTT-команду з req_id та очікує фактичного підтвердження пристрою (smartgarage/esp32/ack).
        Простий PUBACK брокера НЕ змінює reported стан.
        """
        if not self._can_use_mqtt():
            return False

        req_id = str(payload_dict.get("req_id") or f"req-{uuid.uuid4().hex[:12]}")
        cmd_payload = dict(payload_dict)
        cmd_payload.setdefault("v", 1)
        cmd_payload["req_id"] = req_id

        ev = threading.Event()
        with self._ack_lock:
            self._ack_events[req_id] = ev
            self._ack_results.pop(req_id, None)

        with self._lock:
            if target in ("light", "fan") and desired_value is not None:
                self.desired_state[target] = bool(desired_value)
                self.state["desired"] = dict(self.desired_state)
            self.pending_commands[req_id] = {
                "req_id": req_id,
                "topic": topic,
                "target": target,
                "desired": desired_value,
                "ts": time.time(),
            }
            self.state["pending"] = dict(self.pending_commands)
            self.state["ack_status"] = "pending"

        published = self._publish_mqtt(topic, cmd_payload, qos=1, retain=False)
        if not published:
            with self._ack_lock:
                self._ack_events.pop(req_id, None)
                self._ack_results.pop(req_id, None)
            with self._lock:
                self.pending_commands.pop(req_id, None)
                self.state["pending"] = dict(self.pending_commands)
                self.state["ack_status"] = "error"
                self.last_command_ok = False
            return False

        got_ack = ev.wait(timeout=timeout)
        with self._ack_lock:
            self._ack_events.pop(req_id, None)
            ack = self._ack_results.pop(req_id, None)

        with self._lock:
            self.pending_commands.pop(req_id, None)
            self.state["pending"] = dict(self.pending_commands)
            if got_ack and isinstance(ack, dict) and ack.get("status") == "ok":
                if target in ("light", "fan") and desired_value is not None:
                    self.state[target] = bool(desired_value)
                self.last_command_ok = True
                self.state["ack_status"] = "ok"
                self.state["last_seen"] = time.time()
                self.state["transport"] = "mqtt"
                return True

            self.last_command_ok = False
            self.state["ack_status"] = "error" if (got_ack and isinstance(ack, dict)) else "timeout"
            return False

    def _start_network_worker(self):
        if self._network_thread and self._network_thread.is_alive():
            return
        self._network_thread = threading.Thread(target=self._network_worker, daemon=True, name="ESP32-NetworkWorker")
        self._network_thread.start()

    def _network_worker(self):
        while self._running:
            try:
                if not (self._serial and self._serial.is_open):
                    self._poll_network_telemetry()
            except Exception:
                pass
            time.sleep(12)

    def _poll_network_telemetry(self):
        online = self.is_online(timeout=0.8)
        with self._lock:
            self.stats["polls_total"] += 1
            self.stats["last_poll_time"] = time.time()

        if not online:
            with self._lock:
                self.stats["polls_failed"] += 1
            return

        remote = self._send_request("/api/telemetry", method="GET", timeout=2.5)
        if not remote or not isinstance(remote, dict) or not remote.get("floors"):
            ble_data = self._send_request("/api/ble/sensors", method="GET", timeout=2.5)
            if ble_data and isinstance(ble_data, dict):
                if remote and isinstance(remote, dict):
                    remote["floors"] = ble_data.get("floors", {})
                else:
                    remote = ble_data

        if remote and isinstance(remote, dict):
            with self._lock:
                self.stats["polls_success"] += 1
                self.stats["last_successful_poll"] = time.time()
            self.update_from_webhook(remote, transport="http")

    def _find_available_serial_port(self) -> str | None:
        """Auto-discover available USB CDC / Serial ports for ESP32."""
        if self.serial_port_name and os.path.exists(self.serial_port_name):
            return self.serial_port_name
        import glob
        candidates = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
        return candidates[0] if candidates else None

    def _start_serial_reader(self):
        if self._reader_thread and self._reader_thread.is_alive():
            return
        self._reader_thread = threading.Thread(target=self._serial_worker, daemon=True, name="ESP32-SerialWorker")
        self._reader_thread.start()

    def _serial_worker(self):
        last_poll_cmd = 0.0
        while self._running:
            try:
                if self._serial is None:
                    port_to_try = self._find_available_serial_port()
                    if port_to_try and os.path.exists(port_to_try):
                        self._serial = serial.Serial(port_to_try, self.baudrate, timeout=1.0, write_timeout=1.0)
                        self._serial.dtr = False
                        self._serial.rts = False
                        self.serial_port_name = port_to_try
                        with self._lock:
                            self._serial_handshake_verified = False
                            # Port opened, but not online until verified handshake!
                            self.state["transport"] = "serial"
                        self.log_event("connection", "info", "Відкрито USB Serial порт", f"Порт: {self.serial_port_name}. Очікування handshake...")
                        time.sleep(0.3)
                        # Send PING handshake to verify ESP32 identity
                        self._send_raw_serial("CMD:PING")
                        last_poll_cmd = time.time()
                    else:
                        time.sleep(2)
                        continue

                # Check Heartbeat TTL (45s to accommodate BLE polling duration)
                now = time.time()
                last_seen = self.state.get("last_seen") or 0
                if getattr(self, "_serial_handshake_verified", False) and (now - last_seen > 45.0):
                    with self._lock:
                        self._serial_handshake_verified = False
                        self.state["online"] = False
                        if self.state.get("transport") == "serial":
                            self.state["transport"] = "none"
                    self.log_event("connection", "warning", "ESP32 Heartbeat TTL вичерпано", "Втрачено підтверджений зв'язок з ESP32")

                # Periodically query telemetry in background every 5 seconds if verified
                if getattr(self, "_serial_handshake_verified", False) and (now - last_poll_cmd > 5.0):
                    self._send_serial_command("CMD:STATUS")
                    self._send_serial_command("CMD:RF_STATUS")
                    last_poll_cmd = now
                elif not getattr(self, "_serial_handshake_verified", False) and (now - last_poll_cmd > 3.0):
                    self._send_raw_serial("CMD:STATUS")
                    self._send_raw_serial("CMD:PING")
                    last_poll_cmd = now

                try:
                    line = self._serial.readline().decode("utf-8", errors="ignore").strip()
                except Exception as read_err:
                    logger.warning("Помилка читання з Serial: %s", read_err)
                    raise read_err

                if line:
                    try:
                        self._parse_serial_line(line)
                    except Exception as parse_err:
                        logger.error("Помилка обробки рядка Serial '%s': %s", line, parse_err)
            except Exception as err:
                logger.warning("Втрата або збій з'єднання Serial: %s", err)
                if self._serial:
                    try:
                        self._serial.close()
                    except Exception:
                        pass
                    self._serial = None
                    self._serial_handshake_verified = False
                    with self._lock:
                        self.state["online"] = False
                    self.log_event("connection", "warning", "Втрата зв'язку USB Serial", f"Порт {self.serial_port_name} відключено ({err})")
                time.sleep(2)

    def _send_raw_serial(self, cmd: str) -> bool:
        """Send raw line over serial port without handshake requirement."""
        with self._lock:
            if self._serial and self._serial.is_open:
                try:
                    self._serial.write(f"{cmd}\n".encode())
                    self._serial.flush()
                    return True
                except Exception:
                    return False
            return False

    @staticmethod
    def _decode_raw_rf_timings(timings: list[int], sync_us: int = 0) -> dict[str, Any] | None:
        """
        Суворий декодер сирих імпульсів 433 МГц (PWM / EV1527 та Manchester).
        Кадр вважається валідним ВИКЛЮЧНО якщо valid == True до кінця всього кадру,
        кількість бітів точно дорівнює 20, 24 або 32, і немає зайвого хвоста битих імпульсів.
        """
        if not timings or len(timings) < 40:
            return None

        standard_lengths = (20, 24, 32)

        # 1. Декодування PWM (EV1527, PT2262 тощо)
        for offset in (1, 2, 0):
            for invert in (False, True):
                code = 0
                bits = 0
                shorters: list[int] = []
                valid = True

                for i in range(offset, len(timings) - 1, 2):
                    t1 = timings[i]
                    t2 = timings[i + 1]
                    longer = max(t1, t2)
                    shorter = min(t1, t2)

                    # Допуски для 433 МГц OOK (EV1527, PT2262 тощо)
                    if shorter < 95 or shorter > 1300 or longer < 250 or longer > 3800:
                        valid = False
                        break
                    if longer * 10 < shorter * 13:
                        valid = False
                        break

                    bit_val = 1 if (t1 > t2 if not invert else t1 < t2) else 0
                    code = (code << 1) | bit_val
                    bits += 1
                    shorters.append(shorter)
                    if bits > 32:
                        valid = False
                        break

                trailing_count = len(timings) - (offset + bits * 2)
                if valid and bits in standard_lengths and trailing_count <= 1:
                    avg_delay = int(sum(shorters) / len(shorters)) if shorters else 320
                    return {
                        "code": code,
                        "hex": hex(code).upper().replace("X", "x"),
                        "bits": bits,
                        "delay": avg_delay,
                        "protocol": 1,
                        "valid": True,
                        "mode": "raw_pwm",
                    }

        # 2. Суворе декодування Manchester (пульти з рівними півтактами ~95..250 мкс)
        pulses = [t for t in timings[1:] if t >= 95]
        if len(pulses) == len(timings) - 1 and pulses:
            base_t = min(pulses)
            if 95 <= base_t <= 250:
                for offset in (0, 1):
                    half_bits: list[int] = []
                    lvl = 1
                    m_valid = True
                    for dur in timings[1:]:
                        n = round(dur / base_t)
                        if n < 1 or n > 3 or (len(half_bits) + n) > 68:
                            m_valid = False
                            break
                        half_bits.extend([lvl] * n)
                        lvl = 1 - lvl

                    if not m_valid:
                        continue

                    code = 0
                    bits = 0
                    for i in range(offset, len(half_bits) - 1, 2):
                        p = (half_bits[i], half_bits[i + 1])
                        if p == (1, 0):
                            code = (code << 1) | 1
                            bits += 1
                        elif p == (0, 1):
                            code = (code << 1) | 0
                            bits += 1
                        else:
                            m_valid = False
                            break
                        if bits > 32:
                            m_valid = False
                            break

                    trailing_hb = len(half_bits) - (offset + bits * 2)
                    if m_valid and bits in standard_lengths and trailing_hb <= 1:
                        return {
                            "code": code,
                            "hex": hex(code).upper().replace("X", "x"),
                            "bits": bits,
                            "delay": base_t,
                            "protocol": 2,
                            "valid": True,
                            "mode": "raw_manchester",
                        }

        return None

    def _parse_serial_line(self, line: str):
        # 1. Handshake verification response
        if "PONG" in line or "pong" in line or "[SmartGarage]" in line or "[CC1101]" in line or "esp32_smartgarage" in line:
            with self._lock:
                self._serial_handshake_verified = True
                self.state["online"] = True
                self.state["last_seen"] = time.time()
                self.state["transport"] = "serial"
            self.log_event("connection", "success", "Підключено та верифіковано через USB Serial", f"Порт: {self.serial_port_name}")
            return

        if line.startswith("[BLE]") or line.startswith("[AHT10]") or "[RF_" in line:
            with self._lock:
                self.state["last_seen"] = time.time()
                if getattr(self, "_serial_handshake_verified", False):
                    self.state["online"] = True

        if line.startswith("TELEMETRY:"):
            raw_json = line[len("TELEMETRY:"):].strip()
            try:
                data = json.loads(raw_json)
                with self._lock:
                    self._serial_handshake_verified = True
                self.update_from_webhook(data, transport="serial")
            except Exception:
                pass
        elif line.startswith("BLE_DEVICE:"):
            parts = line[len("BLE_DEVICE:"):].split("|")
            info = {}
            for p in parts:
                if "=" in p:
                    k, v = p.split("=", 1)
                    info[k] = v
            mac = info.get("mac")
            if mac:
                with self._lock:
                    if not hasattr(self, "_active_scan_devices") or self._active_scan_devices is None:
                        self._active_scan_devices = {}
                    try:
                        rssi_val = int(info.get("rssi", -99))
                    except ValueError:
                        rssi_val = -99
                    uuid_val = info.get("uuid", "")
                    self._active_scan_devices[mac] = {
                        "mac": mac,
                        "name": info.get("name", ""),
                        "rssi": rssi_val,
                        "service_uuids": [uuid_val] if uuid_val else []
                    }
        elif "[BLE_SCAN] Completed" in line:
            with self._lock:
                if hasattr(self, "_active_scan_devices") and self._active_scan_devices:
                    self.last_ble_scan_results = list(self._active_scan_devices.values())
                else:
                    self.last_ble_scan_results = []
            self.log_event("command", "info", "Сканування BLE завершено", f"Знайдено пристроїв: {len(self.last_ble_scan_results or [])}")
        elif line.startswith("RESP:"):
            raw_json = line[len("RESP:"):].strip()
            try:
                data = json.loads(raw_json)
                if data.get("type") == "ble_scan":
                    devices = data.get("devices", [])
                    for dev in devices:
                        u = dev.get("service_uuid")
                        dev["service_uuids"] = [u] if u else []
                    with self._lock:
                        self.last_ble_scan_results = devices
                elif "cc1101" in data or "rssi" in data or "diag" in data:
                    with self._lock:
                        self._serial_handshake_verified = True
                        if "diag" in data:
                            self.state["rf_diag"] = data
                            self.state["rf_status"] = data
                            self.log_event("rf", "info", "CC1101 SPI Diag", f"VER={data.get('ver')}, MARC={data.get('marc')}, GDO0={data.get('gdo0')}, Edges={data.get('edges')}", data)
                        else:
                            self.state["rf_status"] = data
                elif "rf_sent" in data or "tx_ok" in data:
                    logger.info("RF_SEND response received: %s", data)
                    with self._lock:
                        self._serial_handshake_verified = True
                        self.last_rf_tx_result = {
                            "tx_ok": bool(data.get("tx_ok", data.get("status") == "ok")),
                            "tx_state": data.get("tx_state"),
                            "rx_restored": bool(data.get("rx_restored", True)),
                            "rf_sent": data.get("rf_sent"),
                            "status": data.get("status", "ok"),
                            "time": time.time(),
                        }
                    if hasattr(self, "_rf_tx_event"):
                        self._rf_tx_event.set()
                else:
                    with self._lock:
                        self._serial_handshake_verified = True
                    self.update_from_webhook(data, transport="serial")
            except Exception:
                pass
        elif "[RF_RX]" in line or "[RF_RX_ADAPTIVE]" in line or "[RF_LEARN]" in line or "[RF_RX_RAW]" in line or "[RF_RAW_DATA]" in line:
            # Приклад: [RF_RX] Код: 15835393 (0xF1A101) | Біти: 24 | Протокол: 1 | Затримка: 320
            # Або: [RF_LEARN] {"code":15835393,"hex":"0xF1A101","bits":24,"proto":1,"delay":320}
            # Або: [RF_RAW_DATA] count=55 sync=9800 timings=[...]
            try:
                import re
                code_val = None
                hex_val = None
                bits_val = 24
                proto_val = 1
                delay_val = 320
                sync_val = None
                mode = "standard"

                if "[RF_LEARN]" in line:
                    idx = line.find("[RF_LEARN]")
                    payload_str = line[idx + len("[RF_LEARN]"):].strip()
                    try:
                        learn_data = json.loads(payload_str)
                        code_val = learn_data.get("code")
                        hex_val = learn_data.get("hex")
                        bits_val = learn_data.get("bits", 24)
                        proto_val = learn_data.get("proto", 1)
                        delay_val = learn_data.get("delay", 320)
                        sync_val = learn_data.get("sync")
                        mode = learn_data.get("mode", "learn")
                    except Exception:
                        pass

                if code_val is None:
                    m = re.search(r"Код:\s*(\d+)\s*\((0x[0-9a-fA-F]+)\)\s*\|\s*Біти:\s*(\d+)", line)
                    if m:
                        code_val = int(m.group(1))
                        hex_val = m.group(2)
                        bits_val = int(m.group(3))
                        proto_m = re.search(r"Протокол:\s*(\d+)", line)
                        proto_val = int(proto_m.group(1)) if proto_m else 1
                        delay_m = re.search(r"Затримка:\s*(\d+)", line)
                        delay_val = int(delay_m.group(1)) if delay_m else 320
                        sync_m = re.search(r"Синхропауза:\s*(\d+)", line)
                        sync_val = int(sync_m.group(1)) if sync_m else None
                        mode = "adaptive" if "[RF_RX_ADAPTIVE]" in line else "standard"
                    else:
                        m_raw = re.search(r"Розпізнано:\s*(0x[0-9a-fA-F]+)\s*\((\d+)\)\s*\|\s*Біти:\s*(\d+)", line)
                        if m_raw:
                            hex_val = m_raw.group(1)
                            code_val = int(m_raw.group(2))
                            bits_val = int(m_raw.group(3))
                            sync_m = re.search(r"Sync:\s*(\d+)", line)
                            sync_val = int(sync_m.group(1)) if sync_m else None
                            mode = "raw_adaptive"

                if code_val is None and "[RF_RAW_DATA]" in line:
                    m_timings = re.search(r"timings=\[([0-9,\s]+)\]", line)
                    if m_timings:
                        raw_str = m_timings.group(1).strip()
                        if raw_str:
                            timings = [int(x.strip()) for x in raw_str.split(",") if x.strip().isdigit()]
                            m_sync = re.search(r"sync=(\d+)", line)
                            sync_val = int(m_sync.group(1)) if m_sync else 0
                            decoded = self._decode_raw_rf_timings(timings, sync_val)
                            if decoded and decoded.get("valid"):
                                code_val = decoded["code"]
                                hex_val = decoded["hex"]
                                bits_val = decoded["bits"]
                                delay_val = decoded["delay"]
                                proto_val = decoded.get("protocol", 1)
                                mode = "raw_python"

                if code_val is not None:
                    rf_info = {
                        "code": code_val,
                        "hex": hex_val or hex(code_val),
                        "bits": bits_val,
                        "protocol": proto_val,
                        "delay": delay_val,
                        "sync": sync_val,
                        "timestamp": time.time(),
                        "mode": mode
                    }
                    with self._lock:
                        self.state["last_rf_sniffed"] = rf_info

                    # Передача в RF Manager для дедуплікації та прив'язки дій до зон освітлення
                    res = self.rf_manager.process_rf_event(rf_info, callback_zone_off=self.light_off_zone)

                    log_msg = f"Код: {code_val} ({hex_val}) | Біти: {bits_val} | Протокол: {proto_val} | Затримка: {delay_val} мкс"
                    if res.get("status") == "executed":
                        self.log_event("rf", "success", f"💡 Вимкнено {res.get('zone')} за RF-кнопкою!", log_msg, rf_info)
                    elif res.get("status") == "learning":
                        self.log_event("rf", "info", "📡 Захоплено сигнал у режимі навчання", log_msg, rf_info)
                    elif not res.get("deduplicated"):
                        self.log_event("rf", "info", "📡 Перехоплено 433 МГц радіосигнал", log_msg, rf_info)
                elif "[RF_RX_RAW]" in line or "[RF_RAW_DATA]" in line:
                    self.log_event("rf", "info", "📡 Сигнал 433 МГц виявлено (нерозпізнаний)", line)
                    logger.info("📡 [RF_RAW] %s", line)
                    # НЕ додаємо фіктивні записи з кодом 0x00 у таблицю активності
                else:
                    self.log_event("rf", "info", "ESP32 RF_RX", line)
            except Exception as e:
                self.log_event("rf", "warning", "Помилка парсингу RF_RX", f"{e}: {line}")
        elif "[RF_DETECT]" in line:
            self.log_event("rf", "info", "📡 Сплеск 433 МГц сигналу", line)
            logger.info("📡 [RF_DETECT] %s", line)
        elif "[RF_PULSES]" in line:
            self.log_event("rf", "info", "📡 Зафіксовано радіоімпульси 433 МГц", line)
            logger.info("📡 [RF_PULSES] %s", line)
        else:
            if line:
                # Arbitrary serial line does NOT verify port or make online
                self.log_event("connection", "info", "ESP32 RAW", line)

    def scan_ble(self, duration: int = 15, timeout: float | None = None) -> list:
        """Запустити активне сканування BLE на ESP32 та повернути знайдені пристрої."""
        actual_timeout = timeout if timeout is not None else float(duration + 4)
        with self._lock:
            self.last_ble_scan_results = None
            self._active_scan_devices = {}
        ok = self._send_serial_command(f"CMD:SCAN_BLE:{duration}")
        if not ok:
            # Fallback to HTTP API
            remote = self._send_request(f"/api/ble/scan?duration={duration}", method="GET", timeout=actual_timeout)
            if remote and isinstance(remote, dict) and "devices" in remote:
                return remote["devices"]
            return []

        start_t = time.time()
        while time.time() - start_t < actual_timeout:
            with self._lock:
                if self.last_ble_scan_results is not None:
                    return self.last_ble_scan_results
            time.sleep(0.5)

        with self._lock:
            if hasattr(self, "_active_scan_devices") and self._active_scan_devices:
                return list(self._active_scan_devices.values())
        return []

    def poll_ble(self, timeout: float = 5.0) -> dict:
        """
        Надіслати запит на негайне опитування кліматичних датчиків BLE через ESP32.
        Використовує доступні канали: Serial -> HTTP -> MQTT.
        """
        self.log_event("command", "info", "Запит опитування датчиків", "Відправка запиту на опитування BLE-датчиків...")

        # 1. Спроба через USB Serial
        if self._serial and self._serial.is_open:
            if self._send_serial_command("CMD:POLL_BLE"):
                self.log_event("command", "success", "Команду POLL_BLE надіслано через Serial", "Очікування оновлення телеметрії")
                return {"success": True, "transport": "serial", "message": "Команду надіслано через Serial"}

        # 2. Спроба через HTTP API
        res = self._send_request("/api/ble/refresh", method="POST", timeout=timeout)
        if res and isinstance(res, dict) and res.get("status") == "ok":
            self.log_event("command", "success", "Датчики опитано через HTTP", "ESP32 успішно виконав опитування BLE-датчиків", res)
            time.sleep(0.4)
            self._poll_network_telemetry()
            return {"success": True, "transport": "http", "message": "Опитування успішно виконано через HTTP"}

        # 3. Спроба через MQTT
        if self._mqtt_client and self._mqtt_client.is_connected():
            try:
                mqtt_cfg = config.get("mqtt", {}) if isinstance(config, dict) else {}
                topic_prefix = mqtt_cfg.get("topic_prefix", "smartgarage")
                self._mqtt_client.publish(f"{topic_prefix}/esp32/command", json.dumps({"action": "poll_ble"}))
                self.log_event("command", "success", "Команду надіслано через MQTT", "Очікування оновленої телеметрії від брокера")
                return {"success": True, "transport": "mqtt", "message": "Команду надіслано через MQTT"}
            except Exception:
                pass

        self.log_event("command", "error", "Не вдалося опитати датчики", f"ESP32 недоступний за адресою {self.host}:{self.port}")
        return {"success": False, "error": f"ESP32 офлайн або недоступний ({self.host}:{self.port})"}

    def _send_serial_command(self, cmd: str) -> bool:
        with self._lock:
            if self.mode == "mock":
                return True
            if not getattr(self, "_serial_handshake_verified", False):
                return False
            if self._serial and self._serial.is_open:
                try:
                    self._serial.write(f"{cmd}\n".encode())
                    self._serial.flush()
                    return True
                except Exception:
                    return False
            return False

    def check_connection(self, timeout=0.8) -> dict:
        """
        Активна перевірка доступності ESP32 у мережі з вимірюванням затримки (ping).
        """
        if self.mode == "mock":
            return {"online": True, "latency_ms": 1.2, "host": self.host, "port": self.port, "transport": "mock"}

        if self._serial and self._serial.is_open:
            with self._lock:
                self.state["online"] = True
                self.state["transport"] = "serial"
                if not self.state.get("last_seen"):
                    self.state["last_seen"] = time.time()
            return {"online": True, "latency_ms": 0.5, "host": "USB-Serial", "port": self.serial_port_name, "transport": "serial"}

        t_start = time.time()
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            if self.interface:
                try:
                    s.setsockopt(socket.SOL_SOCKET, 25, self.interface.encode())
                except Exception:
                    pass
            s.connect((self.host, int(self.port)))
            s.close()
            latency = round((time.time() - t_start) * 1000, 1)
            self.last_ping_ms = latency

            with self._lock:
                was_online = self.state.get("online", False)
                self.state["online"] = True
                self.state["last_seen"] = time.time()
                if self.state.get("transport") == "none":
                    self.state["transport"] = "http"

            if not was_online:
                self.log_event("connection", "success", "Зв'язок з ESP32 відновлено", f"Ping: {latency} мс до {self.host}:{self.port}", {"latency_ms": latency})
            return {"online": True, "latency_ms": latency, "host": self.host, "port": self.port, "transport": self.state.get("transport", "http")}
        except Exception as e:
            if s:
                try:
                    s.close()
                except Exception:
                    pass
            with self._lock:
                was_online = self.state.get("online", False)
                self.state["online"] = False

            if was_online:
                self.log_event("connection", "warning", "Втрата зв'язку з ESP32", f"ESP32 ({self.host}:{self.port}) не відповідає: {e}")
            return {"online": False, "latency_ms": None, "host": self.host, "port": self.port, "transport": "none", "error": str(e)}

    def is_online(self, timeout=0.8) -> bool:
        """Перевірка чи контролер ESP32 в мережі."""
        res = self.check_connection(timeout=timeout)
        return bool(res.get("online"))

    def _get_esp32_api_key(self) -> str | None:
        if getattr(self, "api_key", None):
            return str(self.api_key).strip()
        try:
            from server.security.auth import get_expected_esp32_key
            return get_expected_esp32_key()
        except Exception:
            env_key = os.getenv("ESP32_API_KEY")
            return env_key.strip() if env_key else None

    def _send_request(self, endpoint, data=None, method="GET", timeout=2.5):
        if self.mode == "mock":
            return None
        url = f"http://{self.host}:{self.port}{endpoint}"
        esp32_key = self._get_esp32_api_key()

        # 1. Primary: urllib.request
        try:
            body = json.dumps(data).encode("utf-8") if data else None
            headers = {"Connection": "close"}
            if esp32_key:
                headers["X-ESP32-Key"] = esp32_key
                headers["X-API-Key"] = esp32_key
            if data:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as res:
                with self._lock:
                    self.state["last_seen"] = time.time()
                    self.state["transport"] = "http"
                    self.state["online"] = True
                return json.loads(res.read().decode("utf-8"))
        except Exception:
            pass

        # 2. Fallback: curl якщо вказано інтерфейс
        if self.interface:
            try:
                import subprocess
                cmd = [
                    "curl", "--interface", self.interface, "-s",
                    "--connect-timeout", str(max(1, int(timeout))),
                    "--max-time", str(max(2, int(timeout) + 1))
                ]
                if esp32_key:
                    cmd.extend(["-H", f"X-ESP32-Key: {esp32_key}", "-H", f"X-API-Key: {esp32_key}"])
                if method == "POST":
                    cmd.extend(["-X", "POST"])
                    if data:
                        cmd.extend(["-H", "Content-Type: application/json", "-d", json.dumps(data)])
                cmd.append(url)
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2)
                if res.returncode == 0 and res.stdout.strip():
                    parsed = json.loads(res.stdout)
                    with self._lock:
                        self.state["last_seen"] = time.time()
                        self.state["transport"] = "http"
                        self.state["online"] = True
                    return parsed
            except Exception:
                pass

        return None

    # --- DOOR / GATES (Read-Only / Disabled: Gate opening not planned) ---
    def door_open(self):
        with self._lock:
            self.log_event("command", "warning", "Команда воріт", "Відкриття воріт вимкнено: привід не встановлений")
            return "unknown"

    def door_close(self):
        with self._lock:
            self.log_event("command", "warning", "Команда воріт", "Керування воротами вимкнено: привід не встановлений")
            return "unknown"

    def door_toggle(self):
        with self._lock:
            self.log_event("command", "warning", "Команда воріт", "Керування воротами вимкнено: привід не встановлений")
            return "unknown"

    # --- LIGHTS ---
    def light_on(self):
        if self._can_use_mqtt():
            if self._send_mqtt_command_with_ack(
                f"{self.mqtt_topic_prefix}/esp32/cmd/relay",
                {"v": 1, "target": "light", "action": "on"},
                target="light",
                desired_value=True,
            ):
                self.log_event("command", "info", "Керування освітленням", "Світло увімкнено (MQTT ACK)")
                return True
            self.log_event("command", "error", "Керування освітленням", "Немає device ACK або помилка MQTT (light_on)")
            return False

        with self._lock:
            if self._send_serial_command("CMD:LIGHT_ON"):
                self.last_command_ok = True
                self.state["light"] = True
                self.desired_state["light"] = True
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.log_event("command", "info", "Керування освітленням", "Світло увімкнено (Serial)")
                return True

            remote = self._send_request("/api/light/on", method="POST")
            if isinstance(remote, dict) and remote.get("status") != "error":
                self.last_command_ok = True
                self.state["light"] = bool(remote.get("light", True))
                self.desired_state["light"] = bool(self.state["light"])
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.state["transport"] = "http"
                self.log_event("command", "info", "Керування освітленням", "Світло увімкнено (HTTP)")
                return bool(self.state["light"])

            self.last_command_ok = False
            self.log_event("command", "error", "Керування освітленням", "ESP32 офлайн або повернув помилку (light_on)")
            return False

    def light_off(self):
        if self._can_use_mqtt():
            if self._send_mqtt_command_with_ack(
                f"{self.mqtt_topic_prefix}/esp32/cmd/relay",
                {"v": 1, "target": "light", "action": "off"},
                target="light",
                desired_value=False,
            ):
                self.log_event("command", "info", "Керування освітленням", "Світло вимкнено (MQTT ACK)")
                return False
            self.log_event("command", "error", "Керування освітленням", "Немає device ACK або помилка MQTT (light_off)")
            return False

        with self._lock:
            if self._send_serial_command("CMD:LIGHT_OFF"):
                self.last_command_ok = True
                self.state["light"] = False
                self.desired_state["light"] = False
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.log_event("command", "info", "Керування освітленням", "Світло вимкнено (Serial)")
                return False

            remote = self._send_request("/api/light/off", method="POST")
            if isinstance(remote, dict) and remote.get("status") != "error":
                self.last_command_ok = True
                self.state["light"] = bool(remote.get("light", False))
                self.desired_state["light"] = bool(self.state["light"])
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.state["transport"] = "http"
                self.log_event("command", "info", "Керування освітленням", "Світло вимкнено (HTTP)")
                return bool(self.state["light"])

            self.last_command_ok = False
            self.log_event("command", "error", "Керування освітленням", "ESP32 офлайн або повернув помилку (light_off)")
            return False

    def light_toggle(self):
        with self._lock:
            if self.state["light"]:
                return self.light_off()
            return self.light_on()

    def control_zone(self, zone: str, action: str = "off") -> bool:
        """
        Керування пристроєм у зоні (підвал: світло/вентиляція, 2-й поверх: кухня/вітальня/загальне, гараж).
        Підтримує радіореле 433 МГц та прямі апаратні канали.
        """
        zone_norm = (zone or "main_light").lower().strip()
        act_norm = (action or "off").lower().strip()

        if zone_norm in ("main_light", "garage", "floor1", "light"):
            if act_norm == "on":
                return bool(self.light_on())
            else:
                self.light_off()
                self._send_serial_command("CMD:LIGHT:MAIN:OFF")
                return bool(self.last_command_ok)

        elif zone_norm in ("main_fan", "garage_fan"):
            if act_norm == "on":
                return bool(self.fan_on())
            else:
                self.fan_off()
                return bool(self.last_command_ok)

        elif zone_norm in ("all", "all_lights", "всі", "все"):
            if act_norm == "off":
                self.light_off()
                ok_main = bool(self.last_command_ok)
                self._send_serial_command("CMD:LIGHT:MAIN:OFF")
                self._send_serial_command("CMD:LIGHT:BASEMENT:OFF")
                self._send_serial_command("CMD:LIGHT:FLOOR2:OFF")
                any_rf_ok = False
                for z in ("basement_light", "floor2_kitchen", "floor2_living_room"):
                    if hasattr(self, "rf_manager"):
                        r = self.rf_manager.get_relay_by_zone(z)
                        # Для RF-реле з однаковим кодом (toggle) надсилаємо сигнал лише якщо зона зараз увімкнена
                        if r and (r.get("code_on") != r.get("code_off") or r.get("last_action") == "on"):
                            tx_ok = self.rf_transmit(
                                r["code_off"],
                                zone=z,
                                action="off",
                                name=str(r.get("name") or ""),
                                protocol=r.get("protocol", 1),
                                bits=r.get("bits", 24),
                                delay=r.get("delay", 320),
                            )
                            if tx_ok:
                                any_rf_ok = True
                                self.rf_manager.update_relay_state(r["id"], "off")
                return ok_main or any_rf_ok or (self.mode == "mock")
            else:
                return bool(self.light_on())

        # Обробка зон через RfManager та радіореле 433 МГц
        relay = None
        if hasattr(self, "rf_manager"):
            relay = self.rf_manager.get_relay_by_zone(zone_norm)

        if relay:
            code = relay["code_on"] if act_norm == "on" else relay["code_off"]
            name = str(relay.get("name") or zone_norm)
            ok = self.rf_transmit(
                code=code,
                zone=zone_norm,
                action=act_norm,
                name=name,
                protocol=relay.get("protocol", 1),
                bits=relay.get("bits", 24),
                delay=relay.get("delay", 320)
            )
            # Оновлюємо бажаний/останній підтверджений передавачем стан ЛИШЕ після позитивного результату TX
            if ok and hasattr(self, "rf_manager"):
                self.rf_manager.update_relay_state(relay["id"], act_norm)
            return ok

        # Fallback для стандартних зон без окремого запису реле
        if zone_norm in ("basement_light", "basement"):
            if act_norm == "off":
                ok = self._send_serial_command("CMD:LIGHT:BASEMENT:OFF")
                self.log_event("command", "info", "Вимкнення світла: Підвал", "Надіслано команду вимкнення для зони basement_light")
                if hasattr(self, "rf_manager"):
                    self.rf_manager.log_activity("TX", 15835394, action="off", zone="basement_light", details="Fallback serial command")
                return ok
            else:
                return self.rf_transmit(15835393, zone="basement_light", action="on", name="Підвал: Світло")

        elif zone_norm in ("basement_fan", "basement_ventilation"):
            code = 15835395 if act_norm == "on" else 15835396
            return self.rf_transmit(code, zone="basement_fan", action=act_norm, name="Підвал: Вентиляція")

        elif zone_norm in ("floor2_kitchen", "kitchen"):
            code = 15835397 if act_norm == "on" else 15835398
            return self.rf_transmit(code, zone="floor2_kitchen", action=act_norm, name="2-й поверх: Кімната 1 (Кухня)")

        elif zone_norm in ("floor2_living_room", "living_room"):
            code = 15835399 if act_norm == "on" else 15835400
            return self.rf_transmit(code, zone="floor2_living_room", action=act_norm, name="2-й поверх: Кімната 2 (Вітальня)")

        elif zone_norm in ("floor2_light", "floor2"):
            if act_norm == "off":
                ok = self._send_serial_command("CMD:LIGHT:FLOOR2:OFF")
                self.log_event("command", "info", "Вимкнення світла: 2-й поверх", "Надіслано команду вимкнення для зони floor2_light")
                if hasattr(self, "rf_manager"):
                    self.rf_manager.log_activity("TX", 15835394, action="off", zone="floor2_light", details="Fallback serial command")
                return ok
            else:
                return self.rf_transmit(15835394, zone="floor2_light", action="on", name="2-й поверх: Загальне світло")

        else:
            self.log_event("command", "warning", f"Невідома зона '{zone}'", f"Виконується дія за замовчуванням: {act_norm}")
            if act_norm == "off":
                self.light_off()
                return bool(self.last_command_ok)
            return bool(self.light_on())

    def light_off_zone(self, zone: str) -> bool:
        """
        Гарантоване вимкнення світла для окремої зони.
        Ніколи не перемикає (toggle) і не вмикає світло через RF-подію.
        """
        return self.control_zone(zone, "off")

    def rf_transmit(
        self,
        code: int,
        zone: str | None = None,
        action: str = "transmit",
        name: str = "",
        repeats: int = 10,
        protocol: int = 1,
        bits: int = 24,
        delay: int = 320
    ) -> bool:
        """Трансляція 433 МГц радіосигналу в ефір через CC1101 із самоперевіркою та записом у журнал активності."""
        c_int = int(code)
        hex_code = hex(c_int).upper().replace("X", "x")
        from server.devices.rf_manager import ZONE_DESCRIPTIONS
        desc = name or (ZONE_DESCRIPTIONS.get(zone) if zone else f"Код {hex_code}")

        if hasattr(self, "_rf_tx_event"):
            self._rf_tx_event.clear()
        with self._lock:
            self.last_rf_tx_result = None

        ok = False
        used_mqtt = False
        delivery_status = "publish_failed"
        transmitter_confirmed = False
        relay_state_confirmed = False
        d_us = int(delay) if delay else 320
        req_id = f"req-{uuid.uuid4().hex[:12]}"
        mqtt_payload = {"v": 1, "code": c_int, "repeats": repeats, "req_id": req_id}
        if d_us != 320:
            mqtt_payload["delay"] = d_us
            mqtt_payload["pulse_length"] = d_us

        ack_ev: threading.Event | None = None
        if self._can_use_mqtt():
            ack_ev = threading.Event()
            with self._ack_lock:
                self._ack_events[req_id] = ack_ev
                self._ack_results.pop(req_id, None)
            if self._publish_mqtt(f"{self.mqtt_topic_prefix}/esp32/cmd/rf_tx", mqtt_payload):
                ok = True
                used_mqtt = True
                delivery_status = "queued"
                with self._lock:
                    self.pending_commands[req_id] = {
                        "req_id": req_id,
                        "topic": f"{self.mqtt_topic_prefix}/esp32/cmd/rf_tx",
                        "target": "rf",
                        "expected_node": "esp32",
                        "code": c_int,
                        "ts": time.time(),
                    }
                    self.state["pending"] = dict(self.pending_commands)
                    self.last_rf_tx_result = {
                        "tx_ok": False,
                        "tx_state": None,
                        "rx_restored": None,
                        "rf_sent": c_int,
                        "req_id": req_id,
                        "status": "pending_mqtt",
                        "delivery_status": "queued",
                        "transmitter_confirmed": False,
                        "relay_state_confirmed": False,
                        "transport": "mqtt",
                        "time": time.time(),
                    }
                logger.info("RF_SEND queued to MQTT broker: code=%s, delay=%s, req_id=%s", c_int, d_us, req_id)
            else:
                with self._ack_lock:
                    self._ack_events.pop(req_id, None)
                    self._ack_results.pop(req_id, None)
                ack_ev = None
                delivery_status = "publish_failed"
                logger.warning("RF_SEND MQTT publish failed: code=%s, req_id=%s", c_int, req_id)
        elif self._send_serial_command(f"CMD:RF_SEND:{c_int}:{d_us}"):
            ok = True
            delivery_status = "queued"
            logger.info("RF_SEND dispatched to serial: code=%s, delay=%s, ok=%s", c_int, d_us, ok)

        # Очікування фактичного підтвердження від призначеного передавача ESP32
        tx_ok: bool = False
        tx_state: int | None = None
        rx_restored: bool | None = None

        if self.mode == "mock":
            tx_ok = True
            tx_state = 0x13
            rx_restored = True
            transmitter_confirmed = True
            delivery_status = "transmitter_confirmed"
            with self._lock:
                self.last_rf_tx_result = {
                    "tx_ok": True,
                    "tx_state": 0x13,
                    "rx_restored": True,
                    "rf_sent": c_int,
                    "status": "ok",
                    "delivery_status": "transmitter_confirmed",
                    "transmitter_confirmed": True,
                    "relay_state_confirmed": False,
                    "time": time.time(),
                }
        elif used_mqtt and ack_ev is not None:
            got_ack = ack_ev.wait(timeout=float(getattr(self, "_rf_ack_timeout_sec", 2.5)))
            with self._ack_lock:
                self._ack_events.pop(req_id, None)
                ack = self._ack_results.pop(req_id, None)
            with self._lock:
                self.pending_commands.pop(req_id, None)
                self.state["pending"] = dict(self.pending_commands)
                if got_ack and isinstance(ack, dict):
                    ack_status = str(ack.get("status") or "").lower()
                    ack_node = str(ack.get("node") or "esp32").strip().lower()
                    if ack_node in ("", "esp32") and ack_status == "ok":
                        tx_ok = True
                        tx_state = 0x13
                        transmitter_confirmed = True
                        delivery_status = "transmitter_confirmed"
                        self.state["ack_status"] = "ok"
                    else:
                        tx_ok = False
                        tx_state = None
                        delivery_status = "tx_failed"
                        self.state["ack_status"] = "error"
                else:
                    tx_ok = False
                    tx_state = None
                    delivery_status = "timeout_unknown"
                    self.state["ack_status"] = "timeout"

                self.last_rf_tx_result = {
                    "tx_ok": tx_ok,
                    "tx_state": tx_state,
                    "rx_restored": rx_restored,
                    "rf_sent": c_int,
                    "req_id": req_id,
                    "status": "ok" if tx_ok else delivery_status,
                    "delivery_status": delivery_status,
                    "transmitter_confirmed": transmitter_confirmed,
                    "relay_state_confirmed": False,
                    "transport": "mqtt",
                    "time": time.time(),
                }
        elif ok:
            if hasattr(self, "_rf_tx_event"):
                event_set = self._rf_tx_event.wait(timeout=3.0)
                logger.info("RF_SEND event wait result: event_set=%s, last_rf_tx_result=%s", event_set, self.last_rf_tx_result)
            with self._lock:
                if self.last_rf_tx_result:
                    tx_ok = bool(self.last_rf_tx_result.get("tx_ok", False))
                    tx_state = self.last_rf_tx_result.get("tx_state")
                    rx_restored = bool(self.last_rf_tx_result.get("rx_restored", True))
                    transmitter_confirmed = tx_ok
                    delivery_status = "transmitter_confirmed" if tx_ok else "tx_failed"
                    self.last_rf_tx_result["delivery_status"] = delivery_status
                    self.last_rf_tx_result["transmitter_confirmed"] = transmitter_confirmed
                    self.last_rf_tx_result["relay_state_confirmed"] = False
                else:
                    tx_ok = False
                    tx_state = None
                    rx_restored = False
                    delivery_status = "timeout_unknown"
                    self.last_rf_tx_result = {
                        "tx_ok": False,
                        "tx_state": None,
                        "rx_restored": False,
                        "status": "timeout",
                        "delivery_status": "timeout_unknown",
                        "transmitter_confirmed": False,
                        "relay_state_confirmed": False,
                        "time": time.time(),
                    }
        else:
            with self._lock:
                self.last_rf_tx_result = {
                    "tx_ok": False,
                    "tx_state": None,
                    "rx_restored": False,
                    "rf_sent": c_int,
                    "req_id": req_id,
                    "status": delivery_status,
                    "delivery_status": delivery_status,
                    "transmitter_confirmed": False,
                    "relay_state_confirmed": False,
                    "time": time.time(),
                }

        is_success = bool(ok and tx_ok and (rx_restored is not False))
        log_status = "info" if is_success else "error"
        log_title = f"📡 Передача 433 МГц: {desc}"
        state_label = f"0x{tx_state:02X}" if isinstance(tx_state, int) else delivery_status
        rx_label = "OK" if rx_restored is True else ("N/A" if rx_restored is None else "FAIL")
        log_msg = f"Код: {c_int} ({hex_code}) | Дія: {action.upper()} | TX: {'OK' if tx_ok else 'FAIL'} ({delivery_status}, state={state_label}) | Relay feedback: ні"
        self.log_event("rf", log_status, log_title, log_msg, {
            "code": c_int,
            "hex": hex_code,
            "zone": zone,
            "action": action,
            "tx_ok": tx_ok,
            "tx_state": tx_state,
            "rx_restored": rx_restored,
            "delivery_status": delivery_status,
            "transmitter_confirmed": transmitter_confirmed,
            "relay_state_confirmed": relay_state_confirmed,
        })

        if hasattr(self, "rf_manager"):
            self.rf_manager.log_activity(
                direction="TX",
                code=c_int,
                action=action,
                zone=zone,
                zone_title=desc,
                status="success" if is_success else "error",
                details=f"Команда {action.upper()} для {desc} ({delivery_status}, tx_ok={tx_ok}, state={state_label}, rx={rx_label}, relay_confirmed=False)",
                protocol=protocol,
                bits=bits,
                delay=delay
            )
        return is_success

    def rf_pair_relay(self, code: int, duration_sec: int = 15, name: str = "") -> bool:
        """Безперервна трансляція коду для запису в нове радіореле під час сполучення."""
        with self._lock:
            c_int = int(code)
            ok = self._send_serial_command(f"CMD:RF_PAIR:{c_int}:{duration_sec}")
            hex_code = hex(c_int).upper().replace("X", "x")
            desc = name or f"Реле {hex_code}"
            self.log_event(
                "rf", "info", f"📡 Сполучення радіореле: {desc}",
                f"Трансляція коду {c_int} ({hex_code}) на {duration_sec} сек"
            )
            if hasattr(self, "rf_manager"):
                self.rf_manager.log_activity(
                    direction="TX",
                    code=c_int,
                    action="pair",
                    zone_title=f"Сполучення: {desc}",
                    status="info",
                    details=f"Безперервна трансляція {duration_sec}с для прив'язки реле"
                )
            return ok

    def rf_learn_start(self, duration_sec: int = 600) -> bool:
        """Запуск окремого діагностичного режиму навчання 433 МГц (Serial або MQTT)."""
        with self._lock:
            if hasattr(self, "rf_manager"):
                self.rf_manager.start_learning(duration_sec)
            cmd = f"CMD:RF_LEARN:START:{duration_sec}"
            ok = False
            if self._can_use_mqtt() and self._publish_mqtt(f"{self.mqtt_topic_prefix}/esp32/command", cmd):
                ok = True
            else:
                ok = self._send_serial_command(cmd)
            self.log_event("rf", "info", "Режим навчання 433 МГц", f"Запущено режим навчання на {duration_sec} сек")
            return ok

    def rf_learn_stop(self) -> bool:
        """Зупинка режиму навчання 433 МГц (Serial або MQTT)."""
        with self._lock:
            if hasattr(self, "rf_manager"):
                self.rf_manager.stop_learning()
            cmd = "CMD:RF_LEARN:STOP"
            ok = False
            if self._can_use_mqtt() and self._publish_mqtt(f"{self.mqtt_topic_prefix}/esp32/command", cmd):
                ok = True
            else:
                ok = self._send_serial_command(cmd)
            self.log_event("rf", "info", "Режим навчання 433 МГц", "Зупинено режим навчання")
            return ok

    def rf_learn_status(self) -> dict:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.get_learning_status()
        return {"learning_active": False, "remaining_sec": 0, "captured_count": 0, "recent_events": []}

    def get_rf_mappings(self) -> dict:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.get_mappings()
        return {}

    def set_rf_mapping(self, code: int, zone: str, name: str = "", action: str = "off", **kwargs) -> bool:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.set_mapping(code=code, zone=zone, name=name, action="off", **kwargs)
        return False

    def delete_rf_mapping(self, code: int) -> bool:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.delete_mapping(code)
        return False

    def get_rf_relays(self) -> dict:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.get_relays()
        return {}

    def set_rf_relay(self, relay_id: str, zone: str, name: str, code_on: int, code_off: int, **kwargs) -> bool:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.set_relay(relay_id=relay_id, zone=zone, name=name, code_on=code_on, code_off=code_off, **kwargs)
        return False

    def delete_rf_relay(self, relay_id: str) -> bool:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.delete_relay(relay_id)
        return False

    def test_rf_relay(self, relay_id: str, action: str = "on") -> bool:
        if hasattr(self, "rf_manager"):
            relay = self.rf_manager.get_relay(relay_id)
            if relay:
                code = relay["code_on"] if action.lower() == "on" else relay["code_off"]
                return self.rf_transmit(
                    code=code,
                    zone=relay.get("zone"),
                    action=action.lower(),
                    name=str(relay.get("name") or ""),
                    protocol=relay.get("protocol", 1),
                    bits=relay.get("bits", 24),
                    delay=relay.get("delay", 320)
                )
        return False

    def pair_rf_relay(self, relay_id: str, action: str = "on", duration_sec: int = 15) -> bool:
        if hasattr(self, "rf_manager"):
            relay = self.rf_manager.get_relay(relay_id)
            if relay:
                code = relay["code_on"] if action.lower() == "on" else relay["code_off"]
                return self.rf_pair_relay(code, duration_sec=duration_sec, name=f"{relay.get('name')} ({action.upper()})")
        return False

    def get_rf_activity(self, limit: int = 50) -> list:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.get_activity_log(limit=limit)
        return []

    def get_rf_metrics(self) -> dict:
        if hasattr(self, "rf_manager"):
            return self.rf_manager.get_metrics()
        return {}

    def clear_rf_activity(self) -> bool:
        """Очистити журнал активності 433 МГц, останні захоплені пакети та буфер навчання."""
        with self._lock:
            self.state["last_rf_sniffed"] = None
            if hasattr(self, "rf_manager"):
                self.rf_manager.clear_activity_log()
                self.rf_manager.clear_learning_buffer()
        return True

    def rf_pair(self, duration_sec: int = 30) -> bool:
        """Запуск безперервної трансляції коду сполучення для запису в пам'ять реле."""
        with self._lock:
            ok = self._send_serial_command(f"CMD:RF_PAIR:{duration_sec}")
            self.log_event("command", "info", "Режим навчання 433 МГц", f"Запущено постійну трансляцію коду на {duration_sec} сек")
            return ok

    def rf_pair_stop(self) -> bool:
        """Зупинка режиму сполучення."""
        with self._lock:
            ok = self._send_serial_command("CMD:RF_PAIR_STOP")
            self.log_event("command", "info", "Режим навчання 433 МГц", "Зупинено трансляцію коду")
            return ok

    def rf_diag(self) -> bool:
        """Запит детальної апаратної діагностики CC1101."""
        with self._lock:
            return self._send_serial_command("CMD:RF_DIAG")

    def get_rf_diagnostics(self) -> dict[str, Any]:
        """
        Повертає повну, розшифровану апаратну діагностику радіотракту CC1101 (433.92 МГц).
        Включає поточний стан кінцевого автомата (MARCSTATE), точну обчислену частоту,
        режим модуляції, статус піна GDO0, тест шини SPI та лічильник імпульсів.
        """
        with self._lock:
            diag = self.state.get("rf_diag") or self.state.get("rf_status") or {}
            last_sniffed = self.state.get("last_rf_sniffed")
            learning = self.rf_learn_status()
            metrics = self.get_rf_metrics() if hasattr(self, "rf_manager") else {"tx_count": 0, "rx_count": 0}

            # Розшифровка MARCSTATE (стан кінцевого автомата радіоядра TI CC1101)
            marc_raw = diag.get("marc")
            marc_states = {
                0: ("SLEEP", "Сон / вимкнено", "secondary"),
                1: ("IDLE", "Спокій / очікування", "warning"),
                6: ("MANCAL", "Ручне калібрування", "info"),
                7: ("MANRTX", "Перемикання RX/TX", "info"),
                8: ("FS_WAKEUP", "Прокидання синтезатора", "info"),
                9: ("CALIBRATE", "Калібрування PLL", "info"),
                10: ("SETTLING", "Стабілізація частоти", "info"),
                13: ("RX", "Прийом ефіру (демодулятор активний)", "success"),
                14: ("RX_END", "Завершення прийому", "info"),
                17: ("RXFIFO_OVERFLOW", "Переповнення RX буфера", "danger"),
                19: ("TX", "Передача в ефір", "primary"),
                22: ("TXFIFO_UNDERFLOW", "Помилка буфера TX", "danger"),
            }
            marc_key = int(marc_raw) if isinstance(marc_raw, (int, float)) else -1
            marc_info = marc_states.get(
                marc_key,
                (f"0x{marc_key:02X}" if isinstance(marc_raw, int) else "--", "Невідомий стан", "secondary"),
            )

            # Точний динамічний розрахунок робочої частоти за регістрами FREQ[2..0]
            freq_arr = diag.get("f")
            freq_mhz = 433.92
            if isinstance(freq_arr, (list, tuple)) and len(freq_arr) == 3:
                try:
                    f_val = (freq_arr[0] << 16) | (freq_arr[1] << 8) | freq_arr[2]
                    freq_mhz = round((f_val * 26.0) / 65536.0, 3)
                except Exception:
                    freq_mhz = 433.92

            # Тип модуляції (MDMCFG2)
            m2 = diag.get("m2")
            modulation = "ASK / OOK (Пульти EV1527/PT2262)"
            if m2 is not None:
                mod_type = (m2 >> 4) & 0x07
                if mod_type == 3:
                    modulation = "ASK / OOK (Амплітудна модуляція)"
                elif mod_type == 0:
                    modulation = "2-FSK"
                elif mod_type == 1:
                    modulation = "GFSK"
                elif mod_type == 4:
                    modulation = "4-FSK"
                elif mod_type == 7:
                    modulation = "MSK"

            # Режим пакетів (PKTCTRL0)
            pk0 = diag.get("pk0")
            packet_mode = "Асинхронний послідовний на GDO0"
            if pk0 is not None:
                fmt = pk0 & 0x03
                if fmt == 2:
                    packet_mode = "Асинхронний послідовний (прямі імпульси GDO0)"
                elif fmt == 0:
                    packet_mode = "Пакетний режим з FIFO"
                elif fmt == 1:
                    packet_mode = "Синхронний послідовний"

            # Конфігурація піна даних GDO0 (IOCFG0)
            io0 = diag.get("io0")
            gdo0_mode = "0x0D (Serial Data Out демодулятора)"
            if io0 == 0x0D:
                gdo0_mode = "Вихід демодулятора (RX) на пін GDO0"
            elif io0 == 0x2E:
                gdo0_mode = "Hi-Z вхід модулятора (TX) на пін GDO0"

            # Тест шини SPI
            spi_verified = diag.get("bb_tw") == 66  # 0x42
            spi_status_text = "Bit-Bang SPI 500 кГц ✅ (OK, тест 0x42 пройдено)" if spi_verified else "SPI не підтверджено"

            ver = diag.get("ver")
            chip_desc = "Texas Instruments CC1101 (Rev 0x14)" if ver in ("0x14", 0x14) else f"CC1101 ({ver})"

            patable = diag.get("patable")
            agc2 = diag.get("agc2")
            agc1 = diag.get("agc1")
            agc0 = diag.get("agc0")
            frend0 = diag.get("frend0")
            mcsm1 = diag.get("mcsm1")

            agc_formatted = None
            if agc2 is not None and agc1 is not None and agc0 is not None:
                try:
                    agc_formatted = f"{int(agc2):02X}/{int(agc1):02X}/{int(agc0):02X}"
                except (ValueError, TypeError):
                    agc_formatted = None

            return {
                "success": True,
                "available": bool(diag.get("diag") == "spi_active" or spi_verified),
                "frequency_mhz": freq_mhz,
                "frequency_registers": freq_arr or [16, 176, 113],
                "marc_state": marc_raw,
                "marc_state_name": marc_info[0],
                "marc_state_desc": marc_info[1],
                "marc_state_color": marc_info[2],
                "modulation": modulation,
                "filter_bandwidth_khz": 325,
                "packet_mode": packet_mode,
                "gdo0_mode": gdo0_mode,
                "gdo0_level": diag.get("gdo0", 0),
                "edge_count": diag.get("edges", 0),
                "rssi_dbm": diag.get("rssi", -138),
                "spi_status": spi_status_text,
                "chip_version": chip_desc,
                "patable": patable,
                "agc2": agc2,
                "agc1": agc1,
                "agc0": agc0,
                "frend0": frend0,
                "mcsm1": mcsm1,
                "agc_formatted": agc_formatted,
                "pins": {
                    "csn": diag.get("csn", 10),
                    "sck": diag.get("sck", 12),
                    "mosi": diag.get("mosi", 11),
                    "miso": diag.get("miso", 13),
                    "gdo0": diag.get("gdo0_pin", 7),
                },
                "learning": learning,
                "last_captured": last_sniffed,
                "metrics": metrics,
                "raw": diag,
            }

    # --- FAN / VENTILATION ---
    def fan_on(self):
        if self._can_use_mqtt():
            if self._send_mqtt_command_with_ack(
                f"{self.mqtt_topic_prefix}/esp32/cmd/relay",
                {"v": 1, "target": "fan", "action": "on"},
                target="fan",
                desired_value=True,
            ):
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор увімкнено (MQTT ACK)")
                return True
            self.log_event("command", "error", "Керування вентиляцією", "Немає device ACK або помилка MQTT (fan_on)")
            return False

        with self._lock:
            if self._send_serial_command("CMD:FAN_ON"):
                self.last_command_ok = True
                self.state["fan"] = True
                self.desired_state["fan"] = True
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор увімкнено (Serial)")
                return True

            remote = self._send_request("/api/fan/on", method="POST")
            if isinstance(remote, dict) and remote.get("status") != "error":
                self.last_command_ok = True
                self.state["fan"] = bool(remote.get("fan", True))
                self.desired_state["fan"] = bool(self.state["fan"])
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.state["transport"] = "http"
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор увімкнено (HTTP)")
                return bool(self.state["fan"])

            self.last_command_ok = False
            self.log_event("command", "error", "Керування вентиляцією", "ESP32 офлайн або повернув помилку (fan_on)")
            return False

    def fan_off(self):
        if self._can_use_mqtt():
            if self._send_mqtt_command_with_ack(
                f"{self.mqtt_topic_prefix}/esp32/cmd/relay",
                {"v": 1, "target": "fan", "action": "off"},
                target="fan",
                desired_value=False,
            ):
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор вимкнено (MQTT ACK)")
                return False
            self.log_event("command", "error", "Керування вентиляцією", "Немає device ACK або помилка MQTT (fan_off)")
            return False

        with self._lock:
            if self._send_serial_command("CMD:FAN_OFF"):
                self.last_command_ok = True
                self.state["fan"] = False
                self.desired_state["fan"] = False
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор вимкнено (Serial)")
                return False

            remote = self._send_request("/api/fan/off", method="POST")
            if isinstance(remote, dict) and remote.get("status") != "error":
                self.last_command_ok = True
                self.state["fan"] = bool(remote.get("fan", False))
                self.desired_state["fan"] = bool(self.state["fan"])
                self.state["desired"] = dict(self.desired_state)
                self.state["last_seen"] = time.time()
                self.state["transport"] = "http"
                self.log_event("command", "info", "Керування вентиляцією", "Вентилятор вимкнено (HTTP)")
                return bool(self.state["fan"])

            self.last_command_ok = False
            self.log_event("command", "error", "Керування вентиляцією", "ESP32 офлайн або повернув помилку (fan_off)")
            return False

    def fan_toggle(self):
        with self._lock:
            if self.state["fan"]:
                return self.fan_off()
            return self.fan_on()

    # --- TELEMETRY & SENSORS ---
    def get_telemetry(self):
        with self._lock:
            return dict(self.state)

    def update_from_webhook(self, telemetry_dict: dict, transport: str = "http") -> bool:
        """
        Обробка вхідного пакету телеметрії від ESP32.
        Чітко розділяє sample_timestamp (час фізичного виміру на сенсорі),
        heartbeat_timestamp (час зв'язку/отримання payload) та last_known_* значення.
        """
        valid_payload, err_msg = validate_telemetry_payload(telemetry_dict)
        if not valid_payload:
            self.log_event("telemetry", "warning", "Відхилено некоректну телеметрію", err_msg or "Невалідний формат")
            return False

        now = time.time()
        with self._lock:
            # Обчислення базового sample_timestamp пакета
            base_ts = now
            if "timestamp" in telemetry_dict:
                try:
                    cand = float(telemetry_dict["timestamp"])
                    if cand <= now + 60:
                        base_ts = cand
                except (ValueError, TypeError):
                    pass

            base_sample_ts = None
            if "sample_timestamp" in telemetry_dict:
                try:
                    cand = float(telemetry_dict["sample_timestamp"])
                    if cand <= now + 60:  # Захист від майбутніх міток часу
                        base_sample_ts = cand
                except (ValueError, TypeError):
                    base_sample_ts = None
            elif "last_read_ago_sec" in telemetry_dict:
                try:
                    ago = float(telemetry_dict["last_read_ago_sec"])
                    if ago >= 0:
                        base_sample_ts = max(0.0, base_ts - ago)
                except (ValueError, TypeError):
                    base_sample_ts = None

            current_floors = self.state.get("floors", {})
            new_floors = telemetry_dict.get("floors")

            if isinstance(new_floors, dict):
                for fk, fval in new_floors.items():
                    if isinstance(fval, dict):
                        f_name = fval.get("name") or fk
                        f_online = bool(fval.get("online", False))
                        f_temp = fval.get("temperature")
                        f_hum = fval.get("humidity")
                        if f_hum is not None:
                            try:
                                f_hum_val = float(f_hum)
                                if f_hum_val > 100.0:
                                    # Відновлення оригінального 8-бітного байту вологості, якщо ESP32 помилково зчитав 16-біт
                                    rec = round(f_hum_val * 100) & 0xFF
                                    if 0 <= rec <= 100:
                                        f_hum = float(rec)
                                    else:
                                        f_hum = min(100.0, max(0.0, f_hum_val))
                                    fval["humidity"] = f_hum
                            except (ValueError, TypeError):
                                pass
                        f_bat = fval.get("battery")
                        mac = fval.get("mac", "")

                        fval["source"] = SOURCE_ESP32_BRIDGE
                        fval["heartbeat_timestamp"] = now

                        # Визначення sample_timestamp для конкретного датчика
                        f_sample_ts = None
                        invalid_ago = False
                        if "last_read_ago_sec" in fval:
                            try:
                                ago = float(fval["last_read_ago_sec"])
                                if ago >= 0:
                                    f_sample_ts = max(0.0, base_ts - ago)
                                else:
                                    invalid_ago = True
                                    f_online = False
                            except (ValueError, TypeError):
                                invalid_ago = True
                                f_online = False
                        elif "sample_timestamp" in fval:
                            try:
                                cand = float(fval["sample_timestamp"])
                                if cand <= now + 60:
                                    f_sample_ts = cand
                                else:
                                    f_online = False
                                    f_temp = None
                            except (ValueError, TypeError):
                                f_sample_ts = None

                        if f_sample_ts is None and not invalid_ago and f_online and f_temp is not None:
                            f_sample_ts = base_sample_ts if base_sample_ts is not None else base_ts

                        # Якщо мітка часу в майбутньому (> 60 с) — вважаємо недійсною
                        if f_sample_ts is not None and f_sample_ts > now + 60:
                            f_online = False
                            f_temp = None
                            f_sample_ts = None

                        prev = current_floors.get(fk, {})
                        prev_ts = prev.get("sample_timestamp") or prev.get("last_read_ts") or prev.get("last_updated")

                        # Battery-only read або офлайн/невалідна мітка: оновлення клімату не відбувається
                        if f_online and f_temp is not None and f_sample_ts is not None:
                            is_new = True
                            if prev_ts is not None:
                                try:
                                    if float(f_sample_ts) <= float(prev_ts) + 0.001:
                                        is_new = False
                                        f_sample_ts = max(float(prev_ts), float(f_sample_ts))
                                except (ValueError, TypeError):
                                    pass
                            fval["is_new_sample"] = is_new
                            fval["sample_timestamp"] = f_sample_ts
                            fval["last_read_ts"] = f_sample_ts
                            fval["last_updated"] = f_sample_ts
                            fval["current_temperature"] = f_temp
                            fval["current_humidity"] = f_hum
                            fval["last_known_temperature"] = f_temp
                            fval["last_known_humidity"] = f_hum
                            fval["last_read_formatted"] = time.strftime("%H:%M:%S (%d.%m.%Y)", time.localtime(f_sample_ts))
                            fval["last_read_time"] = time.strftime("%H:%M:%S", time.localtime(f_sample_ts))
                            bat_str = f", Заряд: {f_bat}%" if f_bat is not None else ""
                            if is_new:
                                self.log_event(
                                    "sensor_read",
                                    "success",
                                    f"Зчитано датчик: {f_name}",
                                    f"Температура: {f_temp}°C, Вологість: {f_hum}%{bat_str}",
                                    {"floor": fk, "mac": mac, "temp": f_temp, "hum": f_hum, "battery": f_bat, "transport": transport}
                                )
                        else:
                            # Офлайн, застарілий або battery-only стан: current_temperature strictly None, last_updated не чіпаємо
                            fval["online"] = False
                            fval["is_new_sample"] = False
                            fval["current_temperature"] = None
                            fval["current_humidity"] = None

                            prev_temp = prev.get("last_known_temperature") or prev.get("temperature")
                            prev_hum = prev.get("last_known_humidity") or prev.get("humidity")

                            fval["last_known_temperature"] = prev_temp
                            fval["last_known_humidity"] = prev_hum
                            fval["sample_timestamp"] = prev_ts
                            fval["last_read_ts"] = prev_ts
                            fval["last_updated"] = prev_ts
                            fval["temperature"] = prev_temp  # Історичне значення для backward-compatibility
                            fval["humidity"] = prev_hum

                            self.log_event(
                                "sensor_read",
                                "warning",
                                f"Датчик {f_name} недоступний для ESP32",
                                f"ESP32 не зміг отримати свіжий вимір з {mac}",
                                {"floor": fk, "mac": mac, "transport": transport}
                            )

            # Очищення застарілих / заборонених ключів воріт та газу
            telemetry_dict.pop("door", None)
            telemetry_dict.pop("door_installed", None)
            telemetry_dict.pop("door_status", None)
            telemetry_dict.pop("gas_ppm", None)
            telemetry_dict.pop("gas_installed", None)
            telemetry_dict.pop("gas_status", None)

            self.state.update(telemetry_dict)
            self.state["online"] = bool(telemetry_dict.get("online", True))
            self.state["last_seen"] = now
            self.state["heartbeat_timestamp"] = now
            self.state["sample_timestamp"] = base_sample_ts
            self.state["transport"] = transport

        if hasattr(self, "on_telemetry_callback") and callable(self.on_telemetry_callback):
            try:
                self.on_telemetry_callback(telemetry_dict)
            except Exception:
                pass
        return True

    def get_diagnostics(self) -> dict:
        """
        Повна діагностика ESP32 для веб-панелі: статус зв'язку, логи та стан датчиків.
        """
        with self._lock:
            online = self.state.get("online", False)
            last_seen = self.state.get("last_seen")
            transport = self.state.get("transport", "none")
            floors = self.state.get("floors", {})

            # Формування стану кожного датчика
            sensor_details = {}
            for fk, f in floors.items():
                if isinstance(f, dict):
                    lr = f.get("last_read_ts") or f.get("last_updated") or last_seen
                    # Датчик вважається свіжим, тільки якщо отриманий не більше freshness threshold
                    is_fresh = bool(online and f.get("online") and lr and (time.time() - lr < SENSOR_FRESHNESS_THRESHOLD_SECONDS))
                    sensor_details[fk] = {
                        "name": f.get("name", fk),
                        "mac": f.get("mac", ""),
                        "temperature": f.get("temperature"),
                        "humidity": f.get("humidity"),
                        "battery": f.get("battery"),
                        "online": is_fresh,
                        "last_read_ts": lr,
                        "last_read_formatted": time.strftime("%H:%M:%S (%d.%m.%Y)", time.localtime(lr)) if lr else "--",
                        "last_read_time": time.strftime("%H:%M:%S", time.localtime(lr)) if lr else "--:--",
                        "last_read_relative": format_relative_time(lr),
                        "is_stale": not is_fresh if (f.get("temperature") is not None) else False
                    }

            logs_list = list(self.activity_logs)
            logs_list.reverse()  # найновіші спочатку

            return {
                "online": online,
                "host": self.host,
                "port": self.port,
                "transport": transport,
                "last_seen": last_seen,
                "last_seen_formatted": time.strftime("%H:%M:%S (%d.%m.%Y)", time.localtime(last_seen)) if last_seen else "Ніколи",
                "last_seen_time": time.strftime("%H:%M:%S", time.localtime(last_seen)) if last_seen else "--:--",
                "last_seen_relative": format_relative_time(last_seen),
                "ping_ms": self.last_ping_ms,
                "wifi_ip": self.state.get("wifi_ip") or self.host,
                "stats": dict(self.stats),
                "sensors": sensor_details,
                "rf_status": self.state.get("rf_status"),
                "rf_diagnostics": self.get_rf_diagnostics(),
                "rf_learning": self.rf_learn_status(),
                "rf_mappings": self.get_rf_mappings(),
                "last_rf_sniffed": self.state.get("last_rf_sniffed"),
                "logs": logs_list[:80]
            }

    def clear_logs(self):
        """Очистити журнал подій."""
        with self._lock:
            self.activity_logs.clear()
            self.log_event("command", "info", "Журнал очищено", "Користувач очистив журнал подій")

    def close(self):
        self._running = False
        if self._serial:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None
        if self._mqtt_client:
            try:
                self._mqtt_client.disconnect()
            except Exception:
                pass
