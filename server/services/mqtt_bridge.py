#!/usr/bin/env python3
"""
Smart Garage - MQTT Bridge & Home Assistant Auto-Discovery Service (Optional Companion Service)
Опційний супутнім сервіс для інтеграції з Home Assistant (`python -m server.services.mqtt_bridge`).
Connects ESP32, Antigravity AI Core, and Home Assistant via MQTT according to docs/MQTT_CONTRACT.md.
Provides two-way synchronization and publishes retained discovery payloads.
"""
import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

# Compatible import with both aiomqtt and asyncio_mqtt
try:
    from aiomqtt import Client, MqttError, Will
except ImportError:
    from asyncio_mqtt import Client, MqttError, Will  # type: ignore[import-not-found,no-redef]

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [MQTT-Bridge] %(message)s"
)
logger = logging.getLogger("MQTTBridge")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"


def load_config() -> dict[str, Any]:
    """Load configuration from config/config.yaml."""
    cfg: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            import yaml
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
        except Exception as e:
            logger.warning(f"Error loading config.yaml: {e}")
    return cfg


def _is_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def load_mqtt_credentials(
    cfg: dict[str, Any] | None = None,
    args_user: str | None = None,
    args_password: str | None = None,
) -> tuple[str, str | None, bool]:
    """Load and validate MQTT credentials from env/config/CLI.

    Raises ValueError with a clear Ukrainian message if MQTT_ALLOW_ANONYMOUS is disabled
    and MQTT_PASSWORD is missing or left as placeholder 'YOUR_MQTT_PASSWORD'.
    """
    mqtt_cfg = (cfg or {}).get("mqtt", {}) if isinstance(cfg, dict) else {}

    allow_env = os.environ.get("MQTT_ALLOW_ANONYMOUS")
    allow_anonymous = (
        _is_truthy(allow_env)
        if allow_env is not None
        else _is_truthy(mqtt_cfg.get("allow_anonymous", False))
    )

    username = (
        args_user
        or os.environ.get("MQTT_USER")
        or os.environ.get("MQTT_USERNAME")
        or mqtt_cfg.get("username")
        or "smartgarage"
    )
    password = (
        args_password
        or os.environ.get("MQTT_PASSWORD")
        or mqtt_cfg.get("password")
    )

    if not allow_anonymous:
        pwd_str = str(password).strip() if password is not None else ""
        if not pwd_str or pwd_str == "YOUR_MQTT_PASSWORD":
            raise ValueError(
                "Помилка конфігурації MQTT: не задано MQTT_PASSWORD (або залишено плейсхолдер "
                "YOUR_MQTT_PASSWORD), а MQTT_ALLOW_ANONYMOUS не увімкнено. "
                "Вкажіть надійний MQTT_PASSWORD у файлі .env або запустіть "
                "scripts/provision_mosquitto.sh для налаштування брокера Mosquitto."
            )

    return str(username), (str(password) if password is not None else None), allow_anonymous


class SmartGarageMQTTBridge:
    """
    Two-way bridge between Home Assistant MQTT, ESP32 hardware, and Antigravity Core AI.
    Optional companion service: `python -m server.services.mqtt_bridge`.
    """

    def __init__(
        self,
        broker_host: str = "127.0.0.1",
        broker_port: int = 1883,
        username: str | None = "smartgarage",
        password: str | None = None,
        discovery_prefix: str = "homeassistant",
        topic_prefix: str = "smartgarage",
        garage_instance = None,
        allow_anonymous: bool | None = None,
    ):
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.username = username
        self.password = password
        self.discovery_prefix = discovery_prefix
        self.topic_prefix = topic_prefix
        self.garage = garage_instance
        self.allow_anonymous = (
            _is_truthy(os.environ.get("MQTT_ALLOW_ANONYMOUS"))
            if allow_anonymous is None
            else bool(allow_anonymous)
        )

        self.running = False
        self.client: Client | None = None

        # Device info unified block for Home Assistant
        self.device_info = {
            "identifiers": ["smartgarage_antigravity_core"],
            "name": "Smart Garage Antigravity",
            "model": "ESP32-S3 + Antigravity AI Core",
            "manufacturer": "Smart Garage",
            "sw_version": "0.3.0"
        }

        # Cached states
        self.state_light = "OFF"
        self.state_fan = "OFF"
        self.state_esp32_status = "unknown"
        self.state_ai_status = "idle"
        self.latest_telemetry: dict[str, Any] = {}

    def validate_credentials(self) -> None:
        """Ensure MQTT password is configured unless anonymous mode is explicitly enabled."""
        if not self.allow_anonymous:
            pwd_str = str(self.password).strip() if self.password is not None else ""
            if not pwd_str or pwd_str == "YOUR_MQTT_PASSWORD":
                raise ValueError(
                    "Помилка конфігурації MQTT: не задано MQTT_PASSWORD (або залишено плейсхолдер "
                    "YOUR_MQTT_PASSWORD), а MQTT_ALLOW_ANONYMOUS не увімкнено. "
                    "Вкажіть надійний MQTT_PASSWORD у файлі .env або запустіть "
                    "scripts/provision_mosquitto.sh для налаштування брокера Mosquitto."
                )

    async def publish_discovery(self, client: Client):
        """Publish retained Home Assistant MQTT Discovery configuration topics."""
        logger.info(f"Publishing Home Assistant discovery configs (prefix='{self.discovery_prefix}')...")

        # 1. Light Switch
        light_config = {
            "name": "Освітлення Гаража",
            "unique_id": "smartgarage_light_switch",
            "command_topic": f"{self.topic_prefix}/light/set",
            "state_topic": f"{self.topic_prefix}/light/state",
            "payload_on": "ON",
            "payload_off": "OFF",
            "state_on": "ON",
            "state_off": "OFF",
            "icon": "mdi:lightbulb",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/switch/{self.topic_prefix}/light/config",
            payload=json.dumps(light_config, ensure_ascii=False),
            retain=True
        )

        # 4. Exhaust Fan Switch
        fan_config = {
            "name": "Вентиляція Гаража",
            "unique_id": "smartgarage_fan_switch",
            "command_topic": f"{self.topic_prefix}/fan/set",
            "state_topic": f"{self.topic_prefix}/fan/state",
            "payload_on": "ON",
            "payload_off": "OFF",
            "state_on": "ON",
            "state_off": "OFF",
            "icon": "mdi:fan",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/switch/{self.topic_prefix}/fan/config",
            payload=json.dumps(fan_config, ensure_ascii=False),
            retain=True
        )

        # 5. Basement Temperature & Humidity Sensors
        basement_temp = {
            "name": "Підвал Температура",
            "unique_id": "smartgarage_basement_temperature",
            "state_topic": f"{self.topic_prefix}/telemetry",
            "value_template": "{{ value_json.floors.basement.temperature }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/basement_temperature/config",
            payload=json.dumps(basement_temp, ensure_ascii=False),
            retain=True
        )

        basement_hum = {
            "name": "Підвал Вологість",
            "unique_id": "smartgarage_basement_humidity",
            "state_topic": f"{self.topic_prefix}/telemetry",
            "value_template": "{{ value_json.floors.basement.humidity }}",
            "unit_of_measurement": "%",
            "device_class": "humidity",
            "state_class": "measurement",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/basement_humidity/config",
            payload=json.dumps(basement_hum, ensure_ascii=False),
            retain=True
        )

        # 6. Floor 2 Temperature & Humidity Sensors
        floor2_temp = {
            "name": "2-й поверх Температура",
            "unique_id": "smartgarage_floor2_temperature",
            "state_topic": f"{self.topic_prefix}/telemetry",
            "value_template": "{{ value_json.floors.floor2.temperature }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/floor2_temperature/config",
            payload=json.dumps(floor2_temp, ensure_ascii=False),
            retain=True
        )

        floor2_hum = {
            "name": "2-й поверх Вологість",
            "unique_id": "smartgarage_floor2_humidity",
            "state_topic": f"{self.topic_prefix}/telemetry",
            "value_template": "{{ value_json.floors.floor2.humidity }}",
            "unit_of_measurement": "%",
            "device_class": "humidity",
            "state_class": "measurement",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/floor2_humidity/config",
            payload=json.dumps(floor2_hum, ensure_ascii=False),
            retain=True
        )

        # Gas sensor is uninstalled / not planned: no MQ2 discovery published

        # 8. AI Status Sensor
        ai_sensor = {
            "name": "Статус AI Antigravity",
            "unique_id": "smartgarage_ai_status",
            "state_topic": f"{self.topic_prefix}/ai/status",
            "icon": "mdi:robot",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/ai_status/config",
            payload=json.dumps(ai_sensor, ensure_ascii=False),
            retain=True
        )

        # 9. AI Last Response Sensor
        ai_resp_sensor = {
            "name": "Остання відповідь AI",
            "unique_id": "smartgarage_ai_response",
            "state_topic": f"{self.topic_prefix}/ai/response",
            "icon": "mdi:chat-processing",
            "availability_topic": f"{self.topic_prefix}/bridge/status",
            "device": self.device_info
        }
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.topic_prefix}/ai_response/config",
            payload=json.dumps(ai_resp_sensor, ensure_ascii=False),
            retain=True
        )

        logger.info("✅ All Home Assistant MQTT discovery configs published successfully.")

    async def _execute_garage_command(self, action_type: str, param: str) -> str:
        """Forward actions to SmartGarage core or fallback to local HTTP API."""
        if self.garage and hasattr(self.garage, "router"):
            try:
                if action_type == "door":
                    logger.warning("Door command rejected via MQTT: gate drive not installed / disabled.")
                    return "Керування воротами вимкнено: привід воріт не планується / не встановлений"
                elif action_type == "light":
                    if param == "ON":
                        self.garage.esp32.light_on()
                        return "Світло увімкнено"
                    else:
                        self.garage.esp32.light_off()
                        return "Світло вимкнено"
                elif action_type == "fan":
                    if param == "ON":
                        self.garage.esp32.fan_on()
                        return "Вентиляцію увімкнено"
                    else:
                        self.garage.esp32.fan_off()
                        return "Вентиляцію вимкнено"
                elif action_type == "ai":
                    return self.garage.router.execute(param, session_id="homeassistant")
            except Exception as e:
                logger.error(f"Error executing garage action {action_type}:{param}: {e}")
                return str(e)

        # Standalone HTTP Fallback
        import aiohttp
        async with aiohttp.ClientSession() as session:
            try:
                if action_type == "ai":
                    async with session.post("http://127.0.0.1:5000/command", json={"command": param}) as resp:
                        data = await resp.json()
                        return data.get("response", "Виконано")
                elif action_type == "door":
                    logger.warning("HTTP fallback door command rejected: gate drive not installed.")
                    return "Керування воротами вимкнено"
                elif action_type == "light":
                    endpoint = "/api/light/on" if param == "ON" else "/api/light/off"
                    async with session.post(f"http://127.0.0.1:5000{endpoint}") as resp:
                        return "Команду світла надіслано"
                elif action_type == "fan":
                    endpoint = "/api/fan/on" if param == "ON" else "/api/fan/off"
                    async with session.post(f"http://127.0.0.1:5000{endpoint}") as resp:
                        return "Команду вентиляції надіслано"
            except Exception as e:
                logger.error(f"HTTP fallback error for {action_type}: {e}")
                return str(e)
        return ""

    async def handle_message(self, client: Client, topic: str, payload_str: str):
        """Process incoming messages from Home Assistant and ESP32."""
        logger.debug(f"[MQTT RX] {topic}: {payload_str}")

        # 1. Home Assistant re-announced itself online
        if topic == f"{self.discovery_prefix}/status" and payload_str.lower() == "online":
            logger.info("Home Assistant reconnected. Re-publishing auto-discovery configs...")
            await self.publish_discovery(client)
            return

        # 2. Light Control from HA -> SmartGarage & ESP32 relay contract
        if topic == f"{self.topic_prefix}/light/set":
            cmd = payload_str.upper().strip()
            logger.info(f"HA Light Command: {cmd}")
            await self._execute_garage_command("light", cmd)
            relay_cmd = {
                "v": 1,
                "target": "light",
                "action": "on" if cmd == "ON" else "off",
                "req_id": f"ha-light-{int(time.time() * 1000)}",
            }
            await client.publish(
                f"{self.topic_prefix}/esp32/cmd/relay",
                payload=json.dumps(relay_cmd),
                retain=False,
            )
            self.state_light = "ON" if cmd == "ON" else "OFF"
            await client.publish(f"{self.topic_prefix}/light/state", payload=self.state_light, retain=True)

        # 3. Fan Control from HA -> SmartGarage & ESP32 relay contract
        elif topic == f"{self.topic_prefix}/fan/set":
            cmd = payload_str.upper().strip()
            logger.info(f"HA Fan Command: {cmd}")
            await self._execute_garage_command("fan", cmd)
            relay_cmd = {
                "v": 1,
                "target": "fan",
                "action": "on" if cmd == "ON" else "off",
                "req_id": f"ha-fan-{int(time.time() * 1000)}",
            }
            await client.publish(
                f"{self.topic_prefix}/esp32/cmd/relay",
                payload=json.dumps(relay_cmd),
                retain=False,
            )
            self.state_fan = "ON" if cmd == "ON" else "OFF"
            await client.publish(f"{self.topic_prefix}/fan/state", payload=self.state_fan, retain=True)

        # 4. Natural Language AI Command from HA
        elif topic == f"{self.topic_prefix}/ai/command":
            prompt = payload_str.strip()
            if prompt:
                logger.info(f"HA AI Prompt: «{prompt}»")
                await client.publish(f"{self.topic_prefix}/ai/status", payload="processing", retain=False)
                resp = await self._execute_garage_command("ai", prompt)
                await client.publish(f"{self.topic_prefix}/ai/response", payload=resp or "Виконано", retain=False)
                await client.publish(f"{self.topic_prefix}/ai/status", payload="idle", retain=False)
                logger.info(f"HA AI Response: «{resp}»")

        # 5. ESP32 LWT / Status (docs/MQTT_CONTRACT.md)
        elif topic == f"{self.topic_prefix}/esp32/status":
            self.state_esp32_status = payload_str.strip().lower()
            logger.info(f"ESP32 MQTT status: {self.state_esp32_status}")

        # 6. ESP32 Command Acknowledgement (docs/MQTT_CONTRACT.md)
        elif topic == f"{self.topic_prefix}/esp32/ack":
            logger.info(f"ESP32 ACK: {payload_str}")

        # 7. ESP32 Raw Telemetry Ingestion (docs/MQTT_CONTRACT.md)
        elif topic == f"{self.topic_prefix}/esp32/telemetry":
            try:
                data = json.loads(payload_str)
                self.latest_telemetry = data

                relays = data.get("relays") if isinstance(data.get("relays"), dict) else {}
                light_val = data["light"] if "light" in data else relays.get("light")
                fan_val = data["fan"] if "fan" in data else relays.get("fan")

                if "door_status" in data:
                    await client.publish(f"{self.topic_prefix}/door/state", payload=data["door_status"], retain=True)

                if light_val is not None:
                    self.state_light = "ON" if light_val else "OFF"
                    await client.publish(f"{self.topic_prefix}/light/state", payload=self.state_light, retain=True)

                if fan_val is not None:
                    self.state_fan = "ON" if fan_val else "OFF"
                    await client.publish(f"{self.topic_prefix}/fan/state", payload=self.state_fan, retain=True)

                # Re-publish unified telemetry with retain=True for HA sensors
                await client.publish(f"{self.topic_prefix}/telemetry", payload=payload_str, retain=True)

            except Exception as e:
                logger.error(f"Failed to process ESP32 telemetry JSON: {e}")

    async def _periodic_telemetry_sync(self, client: Client):
        """Periodically sync state and telemetry even if ESP32 communicates over HTTP/Serial."""
        while self.running:
            try:
                await asyncio.sleep(10)
                # Pull telemetry from local server or instance
                if self.garage and hasattr(self.garage, "get_floors_telemetry"):
                    st = self.garage.esp32.get_telemetry() if hasattr(self.garage, "esp32") else {}
                    floors = self.garage.get_floors_telemetry()
                    doc = {
                        "device": "smartgarage-core",
                        "light": bool(st.get("light", False)),
                        "fan": bool(st.get("fan", False)),
                        "floors": floors,
                        "timestamp": time.time()
                    }
                    await client.publish(f"{self.topic_prefix}/telemetry", payload=json.dumps(doc), retain=True)
            except Exception as e:
                logger.debug(f"Periodic telemetry sync error: {e}")

    async def run(self):
        """Run MQTT bridge with exponential backoff on disconnects."""
        self.validate_credentials()
        self.running = True
        backoff = 1.0

        # Last Will and Testament: report offline if bridge crashes
        will = Will(
            topic=f"{self.topic_prefix}/bridge/status",
            payload="offline",
            qos=1,
            retain=True
        )

        while self.running:
            try:
                logger.info(f"Connecting to MQTT Broker at {self.broker_host}:{self.broker_port}...")
                client_kwargs: dict[str, Any] = {
                    "hostname": self.broker_host,
                    "port": self.broker_port,
                    "will": will,
                    "identifier": f"{self.topic_prefix}_bridge_{int(time.time())}"
                }
                if self.username:
                    client_kwargs["username"] = self.username
                if self.password:
                    client_kwargs["password"] = self.password

                async with Client(**client_kwargs) as client:
                    self.client = client
                    backoff = 1.0  # Reset backoff on successful connection
                    logger.info("Connected to MQTT Broker!")

                    # Publish Bridge Online status
                    await client.publish(f"{self.topic_prefix}/bridge/status", payload="online", retain=True)
                    await client.publish(f"{self.topic_prefix}/ai/status", payload="idle", retain=True)

                    # Publish Home Assistant Discovery
                    await self.publish_discovery(client)

                    # Subscribe to topics (aligned with docs/MQTT_CONTRACT.md)
                    subscriptions = [
                        (f"{self.discovery_prefix}/status", 1),
                        (f"{self.topic_prefix}/light/set", 1),
                        (f"{self.topic_prefix}/fan/set", 1),
                        (f"{self.topic_prefix}/ai/command", 1),
                        (f"{self.topic_prefix}/esp32/telemetry", 1),
                        (f"{self.topic_prefix}/esp32/status", 1),
                        (f"{self.topic_prefix}/esp32/ack", 1),
                    ]
                    for sub_topic, qos in subscriptions:
                        await client.subscribe(sub_topic, qos=qos)
                        logger.info(f"Subscribed to topic: {sub_topic}")

                    # Spawn background sync loop
                    sync_task = asyncio.create_task(self._periodic_telemetry_sync(client))

                    # Process incoming messages
                    async for message in client.messages:
                        topic = message.topic.value if hasattr(message.topic, "value") else str(message.topic)
                        payload = message.payload.decode("utf-8", errors="ignore")
                        await self.handle_message(client, topic, payload)

            except (MqttError, OSError, Exception) as e:
                if not self.running:
                    break
                logger.warning(f"MQTT connection lost or failed ({e}). Reconnecting in {backoff:.1f}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

        logger.info("MQTT Bridge stopped.")

    def stop(self):
        self.running = False


def main():
    parser = argparse.ArgumentParser(description="Smart Garage MQTT & Home Assistant Discovery Bridge")
    parser.add_argument("--broker", type=str, default="127.0.0.1", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--user", type=str, default=None, help="MQTT username")
    parser.add_argument("--password", type=str, default=None, help="MQTT password")
    args = parser.parse_args()

    cfg = load_config()
    mqtt_cfg = cfg.get("mqtt", {})
    broker = os.environ.get("MQTT_HOST") or mqtt_cfg.get("broker_host", args.broker)
    port = int(os.environ.get("MQTT_PORT") or mqtt_cfg.get("broker_port", args.port))
    disc_prefix = mqtt_cfg.get("discovery_prefix", "homeassistant")
    topic_prefix = mqtt_cfg.get("topic_prefix", "smartgarage")

    try:
        user, pwd, allow_anon = load_mqtt_credentials(
            cfg=cfg,
            args_user=args.user,
            args_password=args.password,
        )
    except ValueError as err:
        logger.error(str(err))
        sys.exit(1)

    bridge = SmartGarageMQTTBridge(
        broker_host=broker,
        broker_port=port,
        username=user,
        password=pwd,
        discovery_prefix=disc_prefix,
        topic_prefix=topic_prefix,
        allow_anonymous=allow_anon,
    )

    def _sig_handler(sig, frame):
        logger.info(f"Shutdown signal ({sig}) received.")
        bridge.stop()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        asyncio.run(bridge.run())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bridge terminated.")


if __name__ == "__main__":
    main()
