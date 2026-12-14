import os
import threading
import time
from datetime import datetime

from server.ai.manager import AIManager
from server.ai.tools import ToolDispatcher
from server.automation.engine import AutomationEngine
from server.commands.processor import CommandProcessor
from server.config import config
from server.devices.bluetooth_sensor import BluetoothSensorManager
from server.devices.bluetooth_speaker import BluetoothSpeakerController
from server.devices.esp32 import ESP32Controller
from server.devices.inverter import InverterClient
from server.devices.presence import PresenceManager
from server.devices.projector import ProjectorController
from server.logger.logger import Logger
from server.memory.memory import Memory
from server.router.router import CommandRouter
from server.sensors.freshness import SENSOR_FRESHNESS_THRESHOLD_SECONDS
from server.services.telegram_bot import TelegramBot
from server.services.voice_queue import VoiceCommandQueue, voice_command_queue
from server.storage.telemetry_db import TelemetryDB
from server.utils.files import FileManager


class SmartGarage:

    def __init__(self, start_workers: bool = True):

        self.logger = Logger()
        self.ai = AIManager()
        self.memory = Memory()
        self.telemetry_db = TelemetryDB()
        self.projector = ProjectorController()
        self.esp32 = ESP32Controller()
        self.speaker = BluetoothSpeakerController(logger=self.logger)
        self.presence = PresenceManager(logger=self.logger, presence_config=config.get("presence", {}))
        self.bt_sensors = BluetoothSensorManager(telemetry_db=self.telemetry_db)
        self.inverter: InverterClient | None = None
        try:
            self.inverter = InverterClient()
        except Exception as e:
            self.logger.error(f"InverterClient initialization failed: {e}")

        self._inverter_alert_lock = threading.Lock()
        self._inverter_stop_event = threading.Event()
        self._inverter_monitor_thread: threading.Thread | None = None
        self._last_grid_available: bool | None = None
        self._low_battery_alert_active: bool = False
        self._last_grid_alert_ts: float = 0.0
        self._last_low_bat_alert_ts: float = 0.0

        self.telegram = TelegramBot(self)

        from server.services.device_service import DeviceService
        self.device_service = DeviceService(
            esp32=self.esp32,
            bt_sensors=self.bt_sensors,
            speaker=self.speaker,
            projector=self.projector,
            presence=self.presence,
            telemetry_db=self.telemetry_db,
        )

        # Wire proactive presence arrival/departure notifications to Telegram & TTS
        _last_owner_greeting_ts = 0.0
        _last_owner_departure_ts = 0.0
        _presence_lock = threading.Lock()
        _guest_alerts_ts: dict[str, float] = {}
        _guest_alert_lock = threading.Lock()

        def _handle_presence_event_async(entry):
            nonlocal _last_owner_greeting_ts, _last_owner_departure_ts
            event = entry.get("event")
            name = entry.get("person_name") or entry.get("device_name") or "Пристрій"
            role = str(entry.get("role") or "").lower()
            zone = entry.get("proximity", "поруч")
            source = str(entry.get("source") or "")
            device_id = str(entry.get("device_id") or "")
            is_owner = ("owner" in role) or ("власник" in name.lower()) or ("юрій" in name.lower())

            # Ignore secondary paired accessory arrivals (e.g. watch paired to phone)
            if source == "paired_with_owner":
                return

            if hasattr(self, "automation") and self.automation:
                try:
                    self.automation.handle_presence_event(entry)
                except Exception as e:
                    self.logger.debug(f"Automation presence event error: {e}")

            # Check device-specific settings if available
            dev = {}
            if hasattr(self, "presence") and self.presence and device_id in self.presence.devices:
                dev = self.presence.devices[device_id]

            now = time.time()
            time_str = datetime.fromtimestamp(now).strftime("%H:%M")

            if event == "ARRIVED":
                if is_owner:
                    # Opt-in check for automatic welcome greeting
                    if not bool(dev.get("auto_welcome", False) and dev.get("opt_in", False)):
                        return

                    with _presence_lock:
                        # Debounce owner greetings to at most once every 10 minutes (600s)
                        if now - _last_owner_greeting_ts < 600:
                            return
                        _last_owner_greeting_ts = now

                    try:
                        greeting_prompt = (
                            f"Власник ({name}) щойно прибув у гараж (зона: {zone}). "
                            f"Сформулюй коротке, ввічливе та технологічне привітання від імені Smart Garage (1-2 речення). "
                            f"Згадай один найважливіший факт про поточний стан (клімат підвалу або готовність гаража)."
                        )
                        ai_greeting = self.ai.chat(greeting_prompt, context_info=self.get_context_snapshot())
                        self.telegram.notify_admin(f"👋 {ai_greeting}")
                    except Exception:
                        self.telegram.notify_admin(f"🔔 *Smart Garage:* Помічено прибуття: `{name}` (зона: `{zone}`)")
                else:
                    # Guest arrival: notifications and automations disabled by default (opt-in required)
                    if not bool(dev.get("opt_in", False) and dev.get("notify_owner", False)):
                        return

                    with _guest_alert_lock:
                        last_guest_ts = _guest_alerts_ts.get(device_id, 0.0)
                        if now - last_guest_ts < 300:  # Debounce to max 1 alert per 5 minutes per device
                            return
                        _guest_alerts_ts[device_id] = now

                    # Neutral Telegram notification to owner (never announce absence to visitor or play absence audio)
                    self.telegram.notify_admin(
                        f"👋 *Smart Garage:* До гаража наблизився пристрій: *{name}* (виявлено о {time_str}, зона: {zone})."
                    )

            elif event == "DEPARTED":
                if is_owner:
                    with _presence_lock:
                        # Debounce owner departures to at most once every 10 minutes (600s)
                        if now - _last_owner_departure_ts < 600:
                            return
                        _last_owner_departure_ts = now

                    alerts = []
                    if hasattr(self, "esp32") and self.esp32:
                        st = self.esp32.get_telemetry()
                        if st.get("light"):
                            alerts.append("💡 Світло залишилося УВІМКНЕНИМ")

                    if alerts:
                        alert_text = "\n".join(f"• {a}" for a in alerts)
                        self.telegram.notify_admin(
                            f"⚠️ *Увага! Ви залишили гараж, але:*\n{alert_text}\n\n"
                            f"Надішліть «вимкни світло» для виправлення."
                        )
                    else:
                        self.telegram.notify_admin("🚗 *Smart Garage:* Власник залишив зону гаража. Безпека в нормі.")

        def _on_presence_event(entry):
            if os.environ.get("TESTING"):
                _handle_presence_event_async(entry)
                return
            # Dispatch to background thread so presence monitor and locks are NEVER blocked
            try:
                threading.Thread(
                    target=_handle_presence_event_async,
                    args=(dict(entry),),
                    daemon=True,
                    name="PresenceEventHandler"
                ).start()
            except Exception as e:
                self.logger.error(f"Error starting presence event handler thread: {e}")

        if hasattr(self.presence, "set_event_callback"):
            self.presence.set_event_callback(_on_presence_event)
        elif hasattr(self.presence, "_event_cb"):
            self.presence._event_cb = _on_presence_event

        self.voice_queue = voice_command_queue
        self._voice_worker_thread: threading.Thread | None = None

        if start_workers and not os.environ.get("TESTING"):
            self.bt_sensors.start()
            self.presence.start()
            self.telegram.start()
            self._start_voice_worker()
            if self.inverter is not None and getattr(self.inverter, "enabled", False):
                try:
                    self.inverter.start_polling()
                    self._start_inverter_monitor()
                except Exception as e:
                    self.logger.error(f"Failed to start inverter polling: {e}")

        self.automation = AutomationEngine(self.esp32, self.projector, self.memory, self.logger)

        def _on_esp32_telemetry(data):
            if hasattr(self, "automation") and self.automation:
                self.automation.evaluate_telemetry(data)
            now = time.time()
            if "floors" in data and hasattr(self, "bt_sensors") and self.bt_sensors:
                with self.bt_sensors._lock:
                    for fk, fval in data["floors"].items():
                        if not isinstance(fval, dict):
                            continue
                        mac = fval.get("mac")
                        if mac and mac in self.bt_sensors.sensors:
                            s = self.bt_sensors.sensors[mac]
                            is_online = fval.get("online", True) is not False
                            s["online"] = is_online
                            if is_online:
                                if fval.get("temperature") is not None:
                                    s["temperature"] = fval["temperature"]
                                if fval.get("humidity") is not None:
                                    s["humidity"] = fval["humidity"]
                                if fval.get("battery") is not None:
                                    s["battery"] = fval["battery"]
                                raw_ts = fval.get("sample_timestamp")
                                if raw_ts is None:
                                    raw_ts = fval.get("last_updated")
                                if raw_ts is not None:
                                    try:
                                        parsed_ts = float(raw_ts)
                                        if parsed_ts <= now + 60.0:
                                            s["last_updated"] = parsed_ts
                                    except (TypeError, ValueError):
                                        s["last_updated"] = now
                                else:
                                    s["last_updated"] = now
                self.bt_sensors._save_cache()
            if hasattr(self, "telemetry_db") and self.telemetry_db and "floors" in data:
                for fk, fval in data["floors"].items():
                    if not isinstance(fval, dict):
                        continue
                    if fval.get("online") is not True:
                        continue
                    if fval.get("is_new_sample", True) is False:
                        continue
                    if fval.get("temperature") is None:
                        continue
                    raw_ts = fval.get("sample_timestamp")
                    if raw_ts is None:
                        raw_ts = fval.get("last_updated")
                    try:
                        sample_ts = float(raw_ts) if raw_ts is not None else now
                    except (TypeError, ValueError):
                        continue
                    if sample_ts > now + 60.0 or (now - sample_ts) > SENSOR_FRESHNESS_THRESHOLD_SECONDS:
                        continue
                    self.telemetry_db.record(
                        floor=fk,
                        temperature=fval["temperature"],
                        humidity=fval.get("humidity"),
                        battery=fval.get("battery"),
                        mac=fval.get("mac"),
                        sensor_name=fval.get("name"),
                        sample_timestamp=sample_ts,
                    )

        self.esp32.on_telemetry_callback = _on_esp32_telemetry

        self.commands = CommandProcessor(self.logger, self.memory, self.projector, self.esp32, self.automation, self.bt_sensors, speaker=self.speaker, presence=self.presence, telemetry_db=self.telemetry_db)
        self.tool_dispatcher = ToolDispatcher(self)
        if hasattr(self.ai, "set_tool_dispatcher"):
            self.ai.set_tool_dispatcher(self.tool_dispatcher)

        self.router = CommandRouter(
            self.commands,
            self.ai,
            context_provider=self.get_context_snapshot
        )

    def get_floors_telemetry(self) -> dict:
        """Returns unified floor telemetry merged from BluetoothSensorManager (host) and ESP32."""
        floors = {}
        if hasattr(self, "bt_sensors") and self.bt_sensors:
            t = self.bt_sensors.get_telemetry()
            floors = dict(t.get("floors", {}))

        if hasattr(self, "esp32") and self.esp32:
            st = self.esp32.get_telemetry()
            esp_floors = st.get("floors", {})
            if isinstance(esp_floors, dict):
                for fk, fval in esp_floors.items():
                    if isinstance(fval, dict) and fval.get("mac"):
                        is_esp_online = bool(fval.get("online", False))
                        if is_esp_online and fval.get("temperature") is not None:
                            if fk not in floors:
                                floors[fk] = dict(fval)
                            else:
                                floors[fk] = dict(floors[fk])
                                floors[fk]["temperature"] = fval["temperature"]
                                floors[fk]["humidity"] = fval.get("humidity", floors[fk].get("humidity"))
                                floors[fk]["battery"] = fval.get("battery", floors[fk].get("battery"))
                                floors[fk]["online"] = True
                            floors[fk]["current_temperature"] = fval["temperature"]
                            floors[fk]["last_known_temperature"] = fval["temperature"]
                            if floors[fk].get("humidity") is not None:
                                floors[fk]["current_humidity"] = floors[fk]["humidity"]
                                floors[fk]["last_known_humidity"] = floors[fk]["humidity"]
                            floors[fk]["installed"] = True
                            floors[fk]["mac"] = fval.get("mac")
                            floors[fk]["last_updated"] = fval.get("last_updated") or time.time()
                            floors[fk]["source"] = "esp32"
                        elif fk in floors and fval.get("temperature") is not None:
                            # Зберігаємо останні дійсні виміри температури як last_known, але не як current
                            if floors[fk].get("temperature") is None:
                                floors[fk]["last_known_temperature"] = fval["temperature"]
                                floors[fk]["last_known_humidity"] = fval.get("humidity", floors[fk].get("humidity"))
                                floors[fk]["temperature"] = fval["temperature"]
                                floors[fk]["humidity"] = fval.get("humidity", floors[fk].get("humidity"))
                                floors[fk]["current_temperature"] = None
                                floors[fk]["online"] = False

        # Fallback to SQLite TelemetryDB for any floor missing live temperature (e.g. floor1 when ESP32 is unplugged)
        if hasattr(self, "telemetry_db") and self.telemetry_db:
            try:
                latest_db = self.telemetry_db.get_latest_by_floor()
                for fk, db_rec in latest_db.items():
                    if not isinstance(db_rec, dict) or db_rec.get("temperature") is None:
                        continue
                    cur = dict(floors.get(fk, {}))
                    cur_temp = cur.get("temperature") if cur.get("temperature") is not None else cur.get("last_known_temperature")
                    if cur_temp is None:
                        cur["last_known_temperature"] = db_rec.get("temperature")
                        cur["last_known_humidity"] = db_rec.get("humidity")
                        cur["current_temperature"] = None
                        cur["current_humidity"] = None
                        cur["temperature"] = db_rec.get("temperature")
                        cur["humidity"] = db_rec.get("humidity")
                        cur["online"] = False
                        cur["status"] = "stale"
                        cur["is_stale"] = True
                        cur["source"] = cur.get("source") or "sqlite_history"
                        cur["mac"] = cur.get("mac") or db_rec.get("mac") or ("ESP32-AHT10" if fk == "floor1" else None)
                        cur["installed"] = True
                        cur["last_updated"] = db_rec.get("timestamp")
                        floors[fk] = cur
            except Exception:
                pass
        return floors

    def get_context_snapshot(self) -> str:
        """Builds an informative, compact text snapshot of the garage's real-time state for AI."""
        import time
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        lines = [f"- Дата та час: {now_str}"]

        # 1. Hardware / ESP32
        if hasattr(self, "esp32") and self.esp32:
            st = self.esp32.get_telemetry()
            esp_status = "онлайн (USB-Serial)" if st.get("online") else "офлайн"
            relays_installed = st.get("relays_installed", False)
            if not relays_installed:
                lines.append(f"- Обладнання ESP32-S3: {esp_status}")
            else:
                light = "увімкнено" if st.get("light") else "вимкнено"
                fan = "увімкнено" if st.get("fan") else "вимкнено"
                lines.append(f"- Обладнання ESP32-S3: {esp_status} | Світло: {light} | Вентиляція: {fan}")
            if st.get("basement_light") is not None:
                b_light = "увімкнено" if st.get("basement_light") else "вимкнено"
                b_raw = st.get("basement_light_raw")
                raw_info = f" (АЦП={b_raw})" if b_raw is not None else ""
                lines.append(f"- Світло в підвалі (фоторезистор): {b_light}{raw_info}")

        # 2. Climate across floors
        floors = self.get_floors_telemetry()
        fb = floors.get("basement", {})
        f2 = floors.get("floor2", {})
        f1 = floors.get("floor1", {})

        def _fmt_desc(f_data, default_text="немає даних"):
            cur_temp = f_data.get("current_temperature")
            last_temp = f_data.get("last_known_temperature")
            temp = cur_temp if cur_temp is not None else (
                f_data.get("temperature") if f_data.get("temperature") is not None else last_temp
            )
            hum = f_data.get("current_humidity")
            if hum is None:
                hum = f_data.get("humidity") if f_data.get("humidity") is not None else f_data.get("last_known_humidity")
            if temp is not None:
                hum_str = f", вологість {hum}%" if hum is not None else ""
                is_stale_or_offline = (
                    f_data.get("online") is False
                    or f_data.get("status") in ("stale", "offline")
                    or f_data.get("is_stale") is True
                    or (cur_temp is None and last_temp is not None)
                )
                suffix = " (застарілі дані / офлайн)" if is_stale_or_offline else ""
                return f"{temp}°C{hum_str}{suffix}"
            if not f_data.get("mac") or not f_data.get("installed", True):
                return "очікує встановлення фізичного датчика"
            return default_text

        b_desc = _fmt_desc(fb, "офлайн")
        f2_desc = _fmt_desc(f2, "офлайн")
        f1_desc = _fmt_desc(f1, "очікує встановлення фізичного датчика")

        lines.append(f"- Клімат 1-й поверх (гараж): {f1_desc}")
        lines.append(f"- Клімат Підвал: {b_desc}")
        lines.append(f"- Клімат 2-й поверх: {f2_desc}")
        lines.append(f"- Загальна температура в гаражі: на 1-му поверсі {f1_desc}, у підвалі {b_desc}, на 2-му поверсі {f2_desc}")

        # 3. Presence
        if hasattr(self, "presence") and self.presence:
            p_status = self.presence.get_status()
            present = p_status.get("present_now", [])
            if present:
                names = [f"{d.get('name')} ({d.get('role', 'гість')}, зона: {d.get('proximity', 'поруч')})" for d in present]
                lines.append(f"- Присутність: виявлено поруч: {', '.join(names)}")
            else:
                lines.append("- Присутність: біля гаража наразі нікого не виявлено (власник відсутній)")

        # 4. Multimedia & Audio
        if hasattr(self, "projector") and self.projector:
            proj_online = self.projector.is_reachable()
            lines.append(f"- Проектор HY350MAX: {'онлайн' if proj_online else 'очікування/вимкнено'}")
        if hasattr(self, "speaker") and self.speaker:
            try:
                st = self.speaker.get_status()
                active_name = st.get("name", "Bluetooth-колонка")
                is_conn = st.get("connected", False)
                is_play = st.get("playing", False)
                is_paused = st.get("paused", False)
                vol = st.get("volume", 0)
                track = st.get("current_track") or "радіо/аудіо"

                spk_parts = []
                for s in st.get("speakers", []):
                    s_name = s.get("name")
                    s_state = "підключено" if s.get("connected") else "відключено/офлайн"
                    if s.get("active"):
                        s_state += ", АКТИВНА"
                    spk_parts.append(f"{s_name} ({s_state})")
                spk_summary = "; ".join(spk_parts) if spk_parts else f"{active_name} ({'підключено' if is_conn else 'офлайн'})"

                if is_play:
                    play_desc = f"Транслюється: '{track}' на активну колонку '{active_name}' (гучність {vol}%)"
                elif is_paused:
                    play_desc = f"На паузі: '{track}' на колонці '{active_name}' (гучність {vol}%)"
                else:
                    play_desc = "Зупинено / нічого не транслюється"

                lines.append(f"- Мультимедіа/Аудіо: {play_desc} | Колонки: {spk_summary}")
            except Exception as e:
                lines.append(f"- Мультимедіа/Аудіо: помилка отримання статусу ({e})")

        # 5. Inverter (Hybrid Solar / Backup)
        if getattr(self, "inverter", None) is not None:
            inv = self.get_inverter_status(refresh=False)
            if inv.get("enabled"):
                if inv.get("online"):
                    grid_desc = f"є ({inv.get('grid_voltage')} В)" if inv.get("grid_available") else "відсутня"
                    pv_w = (inv.get("pv1_power") or 0) + (inv.get("pv2_power") or 0)
                    load_w = inv.get("eps_power") or 0
                    temp_c = inv.get("temp_inner")
                    temp_str = f", T={temp_c}°C" if temp_c is not None else ""
                    lines.append(
                        f"- Інвертор: онлайн ({inv.get('status_text', 'ОК')}) | "
                        f"АКБ: {inv.get('battery_soc')}% ({inv.get('battery_voltage')} В) | "
                        f"220В: {grid_desc} | Сонце: {pv_w} Вт | Навантаження: {load_w} Вт{temp_str}"
                    )
                else:
                    lines.append("- Інвертор: офлайн (немає зв'язку)")

        return "\n".join(lines)

    def get_inverter_status(self, refresh: bool = False) -> dict:
        """Повертає актуальний словник стану гібридного інвертора (безпечно при офлайні/помилках)."""
        if getattr(self, "inverter", None) is None:
            return {
                "enabled": False,
                "online": False,
                "error": "Модуль інвертора не ініціалізовано",
                "grid_available": False,
                "low_battery": False,
                "low_battery_pct": 20,
                "status": None,
                "status_text": "Неініціалізовано",
                "pv1_voltage": None,
                "pv2_voltage": None,
                "battery_voltage": None,
                "battery_soc": None,
                "pv1_power": None,
                "pv2_power": None,
                "charge_power": None,
                "discharge_power": None,
                "grid_voltage": None,
                "grid_freq": None,
                "inv_power": None,
                "rec_power": None,
                "eps_voltage": None,
                "eps_freq": None,
                "eps_power": None,
                "grid_to_user_power": None,
                "user_to_grid_power": None,
                "temp_inner": None,
                "temp_rad1": None,
                "temp_rad2": None,
                "dongle_sn": None,
                "inverter_sn": None,
                "last_updated": None,
                "last_updated_iso": None,
            }
        try:
            data = self.inverter.get_status(refresh=refresh)
            if isinstance(data, dict) and data.get("online"):
                self.evaluate_inverter_alerts(data)
            return data
        except Exception as e:
            self.logger.error(f"Error getting inverter status: {e}")
            return {
                "enabled": bool(getattr(self.inverter, "enabled", False)),
                "online": False,
                "error": str(e),
                "grid_available": False,
                "low_battery": False,
                "low_battery_pct": int(getattr(self.inverter, "low_battery_pct", 20) or 20),
                "status": None,
                "status_text": "Помилка",
                "last_updated": None,
                "last_updated_iso": None,
            }

    def evaluate_inverter_alerts(self, data: dict) -> list[str]:
        """Оцінює телеметрію інвертора та надсилає Telegram-сповіщення з антиспамом і гістерезисом."""
        if not isinstance(data, dict) or not data.get("enabled") or not data.get("online"):
            return []

        sent_alerts: list[str] = []
        now = time.time()
        grid_avail = bool(data.get("grid_available", False))
        soc = data.get("battery_soc")
        v_bat = data.get("battery_voltage")
        threshold = int(data.get("low_battery_pct") or 20)

        with self._inverter_alert_lock:
            # 1. Сповіщення про зміну стану мережі 220В
            if self._last_grid_available is None:
                self._last_grid_available = grid_avail
            elif grid_avail != self._last_grid_available:
                self._last_grid_available = grid_avail
                if now - self._last_grid_alert_ts >= 30.0:
                    self._last_grid_alert_ts = now
                    if not grid_avail:
                        eps_w = data.get("eps_power") or 0
                        soc_txt = f"{soc}%" if soc is not None else "--"
                        v_txt = f"{v_bat} В" if v_bat is not None else "--"
                        msg = (
                            f"⚡ *Увага! Зникла мережа 220В!*\n"
                            f"Інвертор перейшов на резервне живлення (АКБ: `{soc_txt}`, `{v_txt}`, навантаження: `{eps_w} Вт`)."
                        )
                    else:
                        gv = data.get("grid_voltage")
                        gf = data.get("grid_freq")
                        soc_txt = f"{soc}%" if soc is not None else "--"
                        msg = (
                            f"✅ *Мережа 220В відновлена!*\n"
                            f"Напруга мережі: `{gv} В` (`{gf} Гц`), заряд АКБ: `{soc_txt}`."
                        )
                    sent_alerts.append(msg)

            # 2. Сповіщення про низький заряд АКБ (гістерезис +5% та антиспам 30 хв)
            if soc is not None:
                if soc <= threshold:
                    if not self._low_battery_alert_active and (now - self._last_low_bat_alert_ts >= 1800.0):
                        self._low_battery_alert_active = True
                        self._last_low_bat_alert_ts = now
                        v_txt = f"{v_bat} В" if v_bat is not None else "--"
                        sent_alerts.append(
                            f"🔋 *Увага! Низький заряд АКБ інвертора:* `{soc}%` (`{v_txt}`) — нижче порогу `{threshold}%`!"
                        )
                elif soc >= threshold + 5:
                    self._low_battery_alert_active = False

        if sent_alerts and getattr(self, "telegram", None) is not None:
            for alert_msg in sent_alerts:
                try:
                    self.telegram.notify_admin(alert_msg)
                except Exception as e:
                    self.logger.debug(f"Failed to send inverter Telegram alert: {e}")

        return sent_alerts

    def _start_inverter_monitor(self) -> None:
        """Запускає легкий фоновий потік перевірки алертів інвертора."""
        if self._inverter_monitor_thread is not None and self._inverter_monitor_thread.is_alive():
            return

        def _monitor_loop() -> None:
            interval = max(5.0, float(getattr(self.inverter, "poll_interval_sec", 15.0) or 15.0))
            while not self._inverter_stop_event.is_set():
                try:
                    if self.inverter is not None:
                        data = self.inverter.get_telemetry()
                        if data.get("online"):
                            self.evaluate_inverter_alerts(data)
                except Exception as e:
                    self.logger.debug(f"Inverter monitor loop error: {e}")
                self._inverter_stop_event.wait(interval)

        self._inverter_stop_event.clear()
        self._inverter_monitor_thread = threading.Thread(
            target=_monitor_loop,
            daemon=True,
            name="InverterAlertMonitor",
        )
        self._inverter_monitor_thread.start()

    def process_voice_command(self, text: str, source: str = "voice", already_queued: bool = False) -> str:
        """
        Processes a voice command with top priority (source: 'voice') through the router / AI pipeline.
        Notifies Telegram admin and returns the AI response.
        """
        text = text.strip()
        if not text:
            return ""

        self.logger.info(f"[Voice AI] Received command with high priority (source='{source}'): «{text}»")
        if not already_queued:
            # Enqueue with metadata marked as executed to maintain audit log and stats without double-execution
            self.voice_queue.put_sync(text, source=source, priority=1, metadata={"executed": True})

        reply = self.router.execute(text, session_id="voice_assistant")

        # Notify Telegram admin if configured
        admin_cid = getattr(self.telegram, "admin_chat_id", None) if hasattr(self, "telegram") and self.telegram else None
        if admin_cid is not None:
            try:
                self.telegram.send_message(
                    int(admin_cid),
                    f"🎙️ *Голосова команда:* «{text}»\n🤖 {reply or 'Команду виконано.'}"
                )
            except Exception as e:
                self.logger.debug(f"Failed to send Telegram voice notification: {e}")

        return reply or "Команду виконано."

    def _start_voice_worker(self):
        """Starts asynchronous background consumer for the voice message queue."""
        import asyncio

        def _loop_runner():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            async def _consumer():
                while True:
                    try:
                        cmd = await self.voice_queue.get()
                        if cmd.metadata and cmd.metadata.get("executed"):
                            continue
                        self.logger.info(f"[VoiceQueueWorker] Processing async command (source={cmd.source}): «{cmd.text}»")
                        reply = self.router.execute(cmd.text, session_id="voice_assistant")
                        admin_cid = getattr(self.telegram, "admin_chat_id", None) if hasattr(self, "telegram") and self.telegram else None
                        if admin_cid is not None:
                            try:
                                self.telegram.send_message(
                                    int(admin_cid),
                                    f"🎙️ *Голосова команда:* «{cmd.text}»\n🤖 {reply or 'Команду виконано.'}"
                                )
                            except Exception:
                                pass
                    except Exception as e:
                        self.logger.error(f"[VoiceQueueWorker] Error in queue consumer: {e}")
                        await asyncio.sleep(1.0)

            loop.run_until_complete(_consumer())

        self._voice_worker_thread = threading.Thread(target=_loop_runner, daemon=True, name="VoiceQueueWorker")
        self._voice_worker_thread.start()
        self.logger.info("VoiceQueueWorker thread initialized.")

    def turn_off_light_zone(self, zone: str) -> bool:
        """Гарантоване вимкнення світла для окремої зони (basement_light, floor2_light, main_light тощо)."""
        if hasattr(self, "esp32") and self.esp32:
            return self.esp32.light_off_zone(zone)
        return False

    def control_zone(self, zone: str, action: str = "off") -> bool:
        """Керування пристроєм у зоні (підвал: світло/вентиляція, 2-й поверх: кухня/вітальня, гараж)."""
        if hasattr(self, "esp32") and self.esp32:
            return self.esp32.control_zone(zone, action)
        return False

    def start(self):

        self.logger.info("Starting Smart Garage...")

        self.ai.info()

        data = self.memory.load()
        self.logger.info(f"Memory: {data}")

        self.logger.info("System ready.")

        text = FileManager.read("README.md")

        if text:
            self.logger.info("README loaded successfully.")
        else:
            self.logger.error("README not found.")

        result = self.commands.execute("status")
        self.logger.info(result)

    def shutdown(self) -> None:
        """Коректно зупиняє фонові сервіси ядра (зокрема інвертор, Telegram, присутність, BLE)."""
        self._inverter_stop_event.set()
        if self._inverter_monitor_thread is not None and self._inverter_monitor_thread.is_alive():
            self._inverter_monitor_thread.join(timeout=2.0)
        for attr in ("inverter", "telegram", "presence", "bt_sensors"):
            svc = getattr(self, attr, None)
            if svc is not None and hasattr(svc, "stop"):
                try:
                    svc.stop()
                except Exception as e:
                    self.logger.debug(f"Error stopping {attr}: {e}")
