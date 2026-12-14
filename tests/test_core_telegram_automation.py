"""
tests/test_core_telegram_automation.py — Модульні тести напряму M1 (track_core):
TelegramBot (fail-closed auth, _send_presence, hermetic config_path),
SmartGarage (presence alerts без воріт, voice_queue без подвійного обліку),
chart_renderer (None у вологості), AutomationEngine + automation_rules.json,
герметичність шляхів та відсутність захардкоджених персональних даних (PII).
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from server.automation.engine import AutomationEngine
from server.devices.presence import PresenceManager
from server.logger.logger import Logger
from server.memory.knowledge_base import BikeKnowledgeBase
from server.memory.memory import Memory
from server.memory.user_profile import UserProfileManager
from server.services.action_scheduler import ActionScheduler
from server.services.telegram_bot import TelegramBot
from server.storage.chart_renderer import generate_climate_chart
from server.storage.telemetry_db import TelemetryDB

REPO_ROOT = Path(__file__).resolve().parent.parent


class _DummyESP32:
    def __init__(self):
        self.light_on_calls = 0
        self.light_off_calls = 0
        self.fan_on_calls = 0
        self.fan_off_calls = 0
        self.zone_calls: list[tuple[str, str]] = []
        self.last_command_ok = True
        self.state = {"light": False, "fan": False, "online": True}

    def light_on(self) -> bool:
        self.light_on_calls += 1
        if self.last_command_ok:
            self.state["light"] = True
            return True
        return False

    def light_off(self) -> bool:
        self.light_off_calls += 1
        if self.last_command_ok:
            self.state["light"] = False
        return False

    def fan_on(self) -> bool:
        self.fan_on_calls += 1
        if self.last_command_ok:
            self.state["fan"] = True
            return True
        return False

    def fan_off(self) -> bool:
        self.fan_off_calls += 1
        if self.last_command_ok:
            self.state["fan"] = False
        return False

    def control_zone(self, zone: str, action: str = "off") -> bool:
        self.zone_calls.append((zone, action))
        return self.last_command_ok

    def get_telemetry(self) -> dict:
        return dict(self.state)


def _make_dummy_garage():
    esp = _DummyESP32()
    router = MagicMock()
    router.execute.return_value = "Виконано"
    presence = MagicMock()
    presence.get_status.return_value = {
        "total_registered": 1,
        "present_count": 0,
        "present_now": [],
        "away_now": [],
        "devices": {},
        "recent_log": [],
    }
    return SimpleNamespace(esp32=esp, router=router, presence=presence)


# ==============================================================================
# 1. TelegramBot Auth, Presence & Hermeticity
# ==============================================================================


class TestTelegramBotSecurityAndPresence:
    def test_no_auto_admin_when_admin_chat_id_empty(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '9876'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = None

        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        bot._process_update({
            "update_id": 1,
            "message": {
                "chat": {"id": 555666777},
                "from": {"first_name": "Unknown"},
                "text": "статус",
            },
        })

        assert bot.admin_chat_id is None
        assert len(sent) == 1
        assert "PIN" in sent[0][1]
        assert "7777" not in sent[0][1]
        assert "наприклад" not in sent[0][1].lower()

    def test_fail_closed_when_pin_unset_or_forbidden(self, tmp_path, monkeypatch):
        monkeypatch.delenv("ADMIN_PIN", raising=False)
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n", encoding="utf-8")

        garage = _make_dummy_garage()
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = None

        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        for candidate in ("", "/start", "7777", "0000", "1234", "9876"):
            bot._process_update({
                "update_id": 2,
                "message": {
                    "chat": {"id": 111222333},
                    "from": {"first_name": "Attacker"},
                    "text": candidate,
                },
            })
            assert bot.admin_chat_id is None

        # Навіть при примусово виставленому слабкому PIN на екземплярі має працювати fail-closed
        bot.admin_pin = "7777"
        bot._process_update({
            "update_id": 3,
            "message": {
                "chat": {"id": 111222333},
                "from": {"first_name": "Attacker"},
                "text": "7777",
            },
        })
        assert bot.admin_chat_id is None
        assert all("7777" not in msg for _, msg in sent)

    def test_grants_admin_only_after_valid_pin_and_persists_hermetically(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '6428'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = None

        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        # Невірний PIN відхиляється
        bot._process_update({
            "update_id": 10,
            "message": {"chat": {"id": 777001}, "from": {"first_name": "Owner"}, "text": "0000"},
        })
        assert bot.admin_chat_id is None

        # Валідний PIN авторизує та зберігає у тестовий config.yaml
        bot._process_update({
            "update_id": 11,
            "message": {"chat": {"id": 777001}, "from": {"first_name": "Owner"}, "text": "/start 6428"},
        })
        assert bot.admin_chat_id == 777001
        assert "777001" in cfg_file.read_text(encoding="utf-8")
        assert any("успішно авторизувалися" in msg for _, msg in sent)

    def test_callback_query_enforces_admin_and_esp32_ssot(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '6428'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = 100500

        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        # Сторонній callback відхилено
        bot._handle_callback_query({
            "id": "cb1",
            "data": "light_on",
            "message": {"chat": {"id": 999999}, "message_id": 1},
        })
        assert garage.esp32.light_on_calls == 0
        assert "Доступ обмежено" in sent[-1][1]

        # Адмін callback при офлайн ESP32 чесно повідомляє про помилку
        garage.esp32.last_command_ok = False
        bot._handle_callback_query({
            "id": "cb2",
            "data": "light_on",
            "message": {"chat": {"id": 100500}, "message_id": 2},
        })
        assert garage.esp32.light_on_calls == 1
        assert "офлайн" in sent[-1][1].lower()

    def test_send_presence_reads_real_presence_keys(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '6428'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        garage.presence.get_status.return_value = {
            "total_registered": 2,
            "present_count": 1,
            "present_now": [
                {
                    "id": "owner_phone",
                    "name": "Власник (Смартфон)",
                    "device_name": "Телефон",
                    "role": "owner",
                    "proximity": "immediate",
                    "last_rssi": -49,
                    "status": "present",
                }
            ],
            "away_now": [{"id": "guest_1", "name": "Гість", "status": "away"}],
            "devices": {},
        }

        bot = TelegramBot(garage, config_path=str(cfg_file))
        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        bot._send_presence(100500)
        assert len(sent) == 1
        msg = sent[0][1]
        assert "Власник (Смартфон)" in msg
        assert "immediate" in msg
        assert "-49" in msg
        assert "Поза зоною зараз: 1" in msg

        # Порожній список
        garage.presence.get_status.return_value = {
            "present_now": [],
            "away_now": [],
            "devices": {},
        }
        bot._send_presence(100500)
        assert "нікого не виявлено" in sent[-1][1].lower()

    def test_telegram_config_path_is_dynamic_under_data_dir(self, tmp_path, monkeypatch):
        custom_dir = tmp_path / "dynamic_sg"
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(custom_dir))
        bot = TelegramBot(_make_dummy_garage())
        assert bot.config_path == custom_dir / "config" / "config.yaml"
        assert REPO_ROOT not in bot.config_path.parents

    def test_empty_string_admin_chat_id_does_not_bypass_auth(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '6428'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = ""

        sent: list[tuple[object, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        bot._process_update({
            "update_id": 20,
            "message": {"chat": {"id": ""}, "from": {"first_name": "Attacker"}, "text": "статус"},
        })
        assert len(sent) == 1
        assert "PIN" in sent[0][1]
        assert garage.router.execute.call_count == 0

        bot._handle_callback_query({
            "id": "cb_empty",
            "data": "light_on",
            "message": {"chat": {"id": ""}, "message_id": 1},
        })
        assert garage.esp32.light_on_calls == 0
        assert "Доступ обмежено" in sent[-1][1]

    def test_rf_sniffer_requires_admin_auth(self, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text("telegram:\n  enabled: true\n  admin_pin: '6428'\n", encoding="utf-8")

        garage = _make_dummy_garage()
        garage.esp32.state["last_rf_sniffed"] = {
            "code": 15835393,
            "hex": "0xF1A101",
            "bits": 24,
            "protocol": 1,
            "delay": 320,
            "timestamp": time.time(),
        }
        bot = TelegramBot(garage, config_path=str(cfg_file))
        bot.admin_chat_id = 100500

        sent: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, reply_markup=None: sent.append((cid, text)) or True  # type: ignore[method-assign]

        # Неавторизований користувач не може переглядати радіокоди
        for cmd in ("/rf", "/sniffer", "сніфер", "радіокод", "📡 радіокод"):
            bot._process_update({
                "update_id": 30,
                "message": {"chat": {"id": 999888}, "from": {"first_name": "Stranger"}, "text": cmd},
            })
            assert "PIN" in sent[-1][1]
            assert "15835393" not in sent[-1][1]
            assert "0xF1A101" not in sent[-1][1]

        # Авторизований адміністратор отримує дані радіосніфера
        bot._process_update({
            "update_id": 31,
            "message": {"chat": {"id": 100500}, "from": {"first_name": "Owner"}, "text": "/rf"},
        })
        assert "15835393" in sent[-1][1]
        assert "0xF1A101" in sent[-1][1]


# ==============================================================================
# 2. SmartGarage Core: Alert & Voice Queue Coordination
# ==============================================================================


class TestSmartGarageCoreM1:
    def test_departure_alert_has_no_gate_mention_and_no_pii(self, monkeypatch):
        from server.core.core import SmartGarage

        sg = SmartGarage(start_workers=False)
        alerts: list[str] = []
        monkeypatch.setattr(sg.telegram, "notify_admin", lambda text: alerts.append(text))
        monkeypatch.setattr(sg.esp32, "mode", "mock")
        sg.esp32.light_on()

        cb = sg.presence.event_callback
        assert cb is not None
        cb({
            "event": "DEPARTED",
            "device_id": "owner_phone",
            "person_name": "Власник",
            "role": "owner",
            "proximity": "away",
            "source": "ble",
        })

        assert len(alerts) == 1
        assert "світло" in alerts[0].lower()
        assert "закрий ворота" not in alerts[0].lower()
        assert "ворота" not in alerts[0].lower()
        assert "юрі" not in alerts[0].lower()

    def test_process_voice_command_already_queued_prevents_double_accounting(self, monkeypatch):
        from server.core.core import SmartGarage

        sg = SmartGarage(start_workers=False)
        if sg.voice_queue._async_queue is not None:
            while not sg.voice_queue._async_queue.empty():
                sg.voice_queue._async_queue.get_nowait()

        monkeypatch.setattr(sg.router, "execute", lambda text, session_id="voice": f"OK:{text}")
        monkeypatch.setattr(sg.telegram, "admin_chat_id", None)

        before = sg.voice_queue.get_stats()["total_received"]
        r1 = sg.process_voice_command("статус", source="voice", already_queued=False)
        assert r1 == "OK:статус"
        assert sg.voice_queue.get_stats()["total_received"] == before + 1

        # Якщо команда вже поставлена у чергу (already_queued=True), лічильник не дублюється
        r2 = sg.process_voice_command("статус", source="queue", already_queued=True)
        assert r2 == "OK:статус"
        assert sg.voice_queue.get_stats()["total_received"] == before + 1


# ==============================================================================
# 3. Chart Renderer Edge Cases (None humidity / temperature)
# ==============================================================================


class TestChartRendererNoneSafety:
    def test_partial_none_humidity(self):
        now = time.time()
        points = [
            {"timestamp": now - 1200, "temperature": 14.0, "humidity": None},
            {"timestamp": now - 600, "temperature": 14.5, "humidity": 58.0},
            {"timestamp": now - 60, "temperature": 14.8, "humidity": None},
        ]
        png = generate_climate_chart(points, {"current_temp": 14.8}, floor_title="Підвал", hours=24.0)
        assert png is not None and png.startswith(b"\x89PNG")

    def test_all_none_humidity(self):
        now = time.time()
        points = [
            {"timestamp": now - 600, "temperature": 18.0, "humidity": None},
            {"timestamp": now - 60, "temperature": 18.5, "humidity": None},
        ]
        png = generate_climate_chart(points, {"current_temp": 18.5}, floor_title="1-й поверх", hours=48.0)
        assert png is not None and png.startswith(b"\x89PNG")

    def test_none_temperature_with_valid_humidity(self):
        now = time.time()
        points = [
            {"timestamp": now - 600, "temperature": None, "humidity": 65.0},
            {"timestamp": now - 60, "temperature": None, "humidity": 67.0},
        ]
        png = generate_climate_chart(points, {"current_hum": 67.0}, floor_title="2-й поверх", hours=168.0)
        assert png is not None and png.startswith(b"\x89PNG")


# ==============================================================================
# 4. AutomationEngine + automation_rules.json Closed Loop
# ==============================================================================


class TestAutomationEngineRulesLoop:
    def _copy_rules(self, tmp_path: Path) -> Path:
        dst = tmp_path / "automation_rules.json"
        shutil.copy(REPO_ROOT / "config" / "automation_rules.json", dst)
        return dst

    def test_loads_default_rules_disabled_and_no_side_effects(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        esp = _DummyESP32()
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=esp, rules_path=rules_file, scheduler=sched)
            rules = engine.list_rules()
            assert len(rules) == 3
            assert all(r["enabled"] is False for r in rules)

            actions = engine.evaluate_telemetry({"motion_detected": False, "owner_present": False}, now=time.time() + 7200)
            assert actions == []
            assert esp.zone_calls == []
            assert esp.light_off_calls == 0
        finally:
            sched.clear()

    def test_toggle_rule_persists_to_json(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=_DummyESP32(), rules_path=rules_file, scheduler=sched)
            updated = engine.toggle_rule("rule_auto_off_basement_inactivity", True)
            assert updated is not None and updated["enabled"] is True

            # Перевіряємо перезавантаження з диска
            reloaded = AutomationEngine(esp32=_DummyESP32(), rules_path=rules_file, scheduler=sched)
            rule = reloaded.get_rule("rule_auto_off_basement_inactivity")
            assert rule is not None and rule["enabled"] is True

            raw_json = json.loads(rules_file.read_text(encoding="utf-8"))
            assert any(r["id"] == "rule_auto_off_basement_inactivity" and r["enabled"] is True for r in raw_json["rules"])
        finally:
            sched.clear()

    def test_inactivity_timeout_respects_presence_and_deduplicates(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        esp = _DummyESP32()
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=esp, rules_path=rules_file, scheduler=sched)
            engine.toggle_rule("rule_auto_off_basement_inactivity", True)

            t0 = 1_700_000_000.0
            # Початковий рух
            engine.evaluate_telemetry({"motion_detected": True, "presence_active": False}, now=t0)
            assert esp.zone_calls == []

            # Через 35 хв, але присутність активна -> не вимикає
            engine.evaluate_telemetry({"motion_detected": False, "presence_active": True}, now=t0 + 35 * 60)
            assert esp.zone_calls == []

            # Через 35 хв без руху та без присутності -> вимикає basement_light 1 раз
            res1 = engine.evaluate_telemetry({"motion_detected": False, "presence_active": False}, now=t0 + 75 * 60)
            assert len(res1) == 1
            assert esp.zone_calls == [("basement_light", "off")]

            # Повторний виклик у тому ж вікні неактивності не дублює дію
            res2 = engine.evaluate_telemetry({"motion_detected": False, "presence_active": False}, now=t0 + 80 * 60)
            assert res2 == []
            assert len(esp.zone_calls) == 1
        finally:
            sched.clear()

    def test_time_schedule_trigger_runs_once_per_day(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        esp = _DummyESP32()
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=esp, rules_path=rules_file, scheduler=sched)
            engine.toggle_rule("rule_auto_off_floor2_schedule", True)

            dt_before = datetime(2026, 12, 4, 22, 59)
            assert engine.evaluate_telemetry({}, now=dt_before.timestamp(), dt=dt_before) == []

            dt_match = datetime(2026, 12, 4, 23, 0)
            res = engine.evaluate_telemetry({}, now=dt_match.timestamp(), dt=dt_match)
            assert len(res) == 1
            assert esp.zone_calls == [("floor2_light", "off")]

            # Та сама хвилина/день — без дублювання
            res_dup = engine.evaluate_telemetry({}, now=dt_match.timestamp() + 15, dt=dt_match)
            assert res_dup == []
            assert len(esp.zone_calls) == 1

            # Наступний день 23:00 — спрацьовує знову
            dt_next_day = datetime(2026, 12, 5, 23, 0)
            res_next = engine.evaluate_telemetry({}, now=dt_next_day.timestamp(), dt=dt_next_day)
            assert len(res_next) == 1
            assert len(esp.zone_calls) == 2
        finally:
            sched.clear()

    def test_owner_departure_schedules_and_cancels_on_return(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        esp = _DummyESP32()
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=esp, rules_path=rules_file, scheduler=sched)
            engine.update_rule("rule_auto_off_garage_departure", params={"delay_seconds": 0.08}, enabled=True)

            # Відхід -> планується таймер, якщо власник повернувся одразу -> таймер скасовується
            scheduled = engine.handle_presence_event({"event": "DEPARTED", "role": "owner"})
            assert len(scheduled) == 1
            assert len(sched.list_active()) == 1

            engine.handle_presence_event({"event": "ARRIVED", "role": "owner"})
            assert len(sched.list_active()) == 0
            time.sleep(0.12)
            assert esp.light_off_calls == 0

            # Повторний відхід без повернення -> виконує light_off після затримки
            engine.handle_presence_event({"event": "DEPARTED", "role": "owner"})
            time.sleep(0.15)
            assert esp.light_off_calls == 1
        finally:
            sched.clear()

    def test_inactivity_timeout_respects_owner_present_without_telemetry_key(self, tmp_path):
        rules_file = self._copy_rules(tmp_path)
        esp = _DummyESP32()
        sched = ActionScheduler()
        try:
            engine = AutomationEngine(esp32=esp, rules_path=rules_file, scheduler=sched)
            engine.toggle_rule("rule_auto_off_basement_inactivity", True)

            t0 = 1_700_000_000.0
            engine.handle_presence_event(
                {"event": "ARRIVED", "role": "owner", "person_name": "Власник"},
                now=t0,
            )

            # Телеметрія ESP32 не містить presence_active / owner_present -> береться self._owner_present == True
            res_present = engine.evaluate_telemetry({"motion_detected": False}, now=t0 + 1900)
            assert res_present == []
            assert esp.zone_calls == []

            # Після відходу власника без руху через інтервал неактивності правило спрацьовує
            engine.handle_presence_event(
                {"event": "DEPARTED", "role": "owner", "person_name": "Власник"},
                now=t0 + 2000,
            )
            res_away = engine.evaluate_telemetry({"motion_detected": False}, now=t0 + 2000 + 35 * 60)
            assert len(res_away) == 1
            assert esp.zone_calls == [("basement_light", "off")]
        finally:
            sched.clear()


# ==============================================================================
# 5. Data Path Isolation (Hermeticity) & No Hardcoded PII
# ==============================================================================


class TestHermeticityAndNoPII:
    def test_logger_uses_smartgarage_data_dir(self, tmp_path, monkeypatch):
        data_dir = tmp_path / "sg_logs_iso"
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(data_dir))
        log = Logger()
        assert log.log_dir == data_dir / "logs"
        assert log.log_file == data_dir / "logs" / "smartgarage.log"
        assert log.log_dir.exists()

    def test_knowledge_base_uses_smartgarage_data_dir(self, tmp_path, monkeypatch):
        data_dir = tmp_path / "sg_kb_iso"
        kb_dir = data_dir / "memory" / "knowledge_base"
        kb_dir.mkdir(parents=True)
        (kb_dir / "test_cat.json").write_text(
            json.dumps({
                "category": "brakes",
                "title": "Гальма",
                "items": [{"component": "Ротор", "torque": "6 Нм", "notes": "CenterLock"}],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(data_dir))

        kb = BikeKnowledgeBase()
        assert kb.kb_dir == kb_dir
        assert "brakes" in kb.list_categories()
        assert len(kb.search("Ротор")) == 1

    def test_memory_dynamic_file_property_respects_data_dir_change(self, tmp_path, monkeypatch):
        dir1 = tmp_path / "mem1"
        dir2 = tmp_path / "mem2"
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir1))
        mem = Memory()
        assert mem.file == dir1 / "memory" / "memory.json"
        # Lazy init: не створює файл до запису
        assert not mem.file.exists()

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir2))
        assert mem.file == dir2 / "memory" / "memory.json"
        mem.set("test_key", "val")
        assert (dir2 / "memory" / "memory.json").exists()
        assert not (dir1 / "memory" / "memory.json").exists()

    def test_telemetry_db_lazy_init_respects_data_dir_change(self, tmp_path, monkeypatch):
        dir1 = tmp_path / "db1"
        dir2 = tmp_path / "db2"
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir1))
        db = TelemetryDB()
        assert not (dir1 / "devices" / "telemetry.db").exists()

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(dir2))
        assert db.db_path == dir2 / "devices" / "telemetry.db"
        assert db.record(floor="basement", temperature=15.5, humidity=60.0, force=True) is True
        assert (dir2 / "devices" / "telemetry.db").exists()
        assert not (dir1 / "devices" / "telemetry.db").exists()

    def test_presence_and_user_profile_contain_no_hardcoded_pii(self, tmp_path):
        pm = PresenceManager(data_dir=tmp_path / "presence")
        devices_blob = json.dumps(pm.devices, ensure_ascii=False)
        log_blob = json.dumps(pm.log, ensure_ascii=False)
        assert "Юрій" not in devices_blob
        assert "Юрій" not in log_blob
        assert "Motorola" not in devices_blob
        assert "Motorola" not in log_blob

        up = UserProfileManager(storage_path=tmp_path / "user_profile.json")
        prompt = up.get_summary_prompt()
        assert "Юрій" not in prompt
        assert "Власник" in prompt


# ==============================================================================
# 6. Audit: Telemetry Freshness, Voice Session ID & MQTT Bridge Credentials
# ==============================================================================


class TestTelemetryFreshnessVoiceAndMqttAudit:
    def test_telemetry_db_rejects_future_and_duplicate_samples(self, tmp_path):
        import sqlite3

        db_path = tmp_path / "telemetry_audit.db"
        db = TelemetryDB(db_path=str(db_path))
        now = time.time()

        # Майбутній timestamp (> now + 60s) має бути відхилений
        assert db.record(floor="basement", temperature=18.2, humidity=55.0, sample_timestamp=now + 120.0) is False

        # Перший валідний вимір приймається
        ts1 = now - 30.0
        assert db.record(floor="basement", temperature=18.2, humidity=55.0, sample_timestamp=ts1) is True

        # Повторний запис з тим самим або старішим sample_timestamp відхиляється
        assert db.record(floor="basement", temperature=18.2, humidity=55.0, sample_timestamp=ts1) is False
        assert db.record(floor="basement", temperature=19.0, humidity=56.0, sample_timestamp=ts1 - 5.0) is False

        # Запис у межах < 1.0с з тими ж значеннями теж відхиляється
        assert db.record(floor="basement", temperature=18.2, humidity=55.0, sample_timestamp=ts1 + 0.5) is False

        conn = sqlite3.connect(str(db_path))
        try:
            count = conn.execute("SELECT COUNT(*) FROM climate_history WHERE floor = 'basement'").fetchone()[0]
            assert count == 1
        finally:
            conn.close()

    def test_core_get_floors_telemetry_and_context_stale_offline_separation(self, tmp_path, monkeypatch):
        from server.core.core import SmartGarage

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(tmp_path / "sg_audit_core"))
        garage = SmartGarage(start_workers=False)

        sample_ts = time.time() - 3600.0
        assert garage.telemetry_db.record(
            floor="floor1",
            temperature=17.5,
            humidity=62.0,
            sample_timestamp=sample_ts,
        ) is True

        # Імітуємо відсутність живих даних від сенсорів / ESP32
        monkeypatch.setattr(garage.bt_sensors, "get_telemetry", lambda: {"floors": {}})
        monkeypatch.setattr(garage.esp32, "get_telemetry", lambda: {"online": False, "floors": {}})

        floors = garage.get_floors_telemetry()
        assert "floor1" in floors
        f1 = floors["floor1"]
        assert f1["current_temperature"] is None
        assert f1["last_known_temperature"] == 17.5
        assert f1["online"] is False
        assert f1["status"] == "stale"

        snapshot = garage.get_context_snapshot()
        assert "(застарілі дані / офлайн)" in snapshot

    def test_mqtt_bridge_requires_password_unless_allow_anonymous(self, monkeypatch):
        import pytest

        from server.services.mqtt_bridge import SmartGarageMQTTBridge, load_mqtt_credentials

        monkeypatch.delenv("MQTT_PASSWORD", raising=False)
        monkeypatch.delenv("MQTT_ALLOW_ANONYMOUS", raising=False)

        with pytest.raises(ValueError) as exc_empty:
            load_mqtt_credentials(cfg={})
        assert ".env" in str(exc_empty.value)
        assert "scripts/provision_mosquitto.sh" in str(exc_empty.value)

        monkeypatch.setenv("MQTT_PASSWORD", "YOUR_MQTT_PASSWORD")
        with pytest.raises(ValueError):
            load_mqtt_credentials(cfg={})

        bridge_no_pwd = SmartGarageMQTTBridge(password=None, allow_anonymous=False)
        with pytest.raises(ValueError):
            bridge_no_pwd.validate_credentials()

        # Якщо MQTT_ALLOW_ANONYMOUS=true — дозволяється без пароля
        monkeypatch.setenv("MQTT_ALLOW_ANONYMOUS", "true")
        monkeypatch.delenv("MQTT_PASSWORD", raising=False)
        user, pwd, allow_anon = load_mqtt_credentials(cfg={})
        assert allow_anon is True
        assert pwd is None

        # Валідний пароль проходить без помилок
        monkeypatch.setenv("MQTT_ALLOW_ANONYMOUS", "false")
        monkeypatch.setenv("MQTT_PASSWORD", "Str0ngPass!23")
        user, pwd, allow_anon = load_mqtt_credentials(cfg={})
        assert allow_anon is False
        assert pwd == "Str0ngPass!23"

    def test_process_voice_command_uses_voice_assistant_session_id(self, tmp_path, monkeypatch):
        from server.core.core import SmartGarage

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(tmp_path / "sg_voice_session"))
        garage = SmartGarage(start_workers=False)

        captured = {}

        def _fake_execute(text, session_id="default"):
            captured["text"] = text
            captured["session_id"] = session_id
            return "Все гаразд"

        monkeypatch.setattr(garage.router, "execute", _fake_execute)
        reply = garage.process_voice_command("яка температура в гаражі")
        assert reply == "Все гаразд"
        assert captured["session_id"] == "voice_assistant"


# ==============================================================================
# 8. Інтеграція інвертора в GarageCore та TelegramBot
# ==============================================================================


class TestInverterCoreAndTelegramIntegration:
    @staticmethod
    def _sample_inverter_state(**overrides) -> dict:
        base = {
            "enabled": True,
            "online": True,
            "error": None,
            "grid_available": True,
            "low_battery": False,
            "low_battery_pct": 20,
            "status": 0x0C,
            "status_text": "Сонце + заряд АКБ",
            "pv1_voltage": 310.5,
            "pv2_voltage": 295.0,
            "battery_voltage": 53.2,
            "battery_soc": 82,
            "pv1_power": 1200,
            "pv2_power": 800,
            "charge_power": 1400,
            "discharge_power": 0,
            "grid_voltage": 228.4,
            "grid_freq": 50.0,
            "inv_power": 0,
            "rec_power": 0,
            "eps_voltage": 228.4,
            "eps_freq": 50.0,
            "eps_power": 600,
            "grid_to_user_power": 0,
            "user_to_grid_power": 0,
            "temp_inner": 34,
            "temp_rad1": 31,
            "temp_rad2": 32,
            "dongle_sn": "BA12345678",
            "inverter_sn": "1234567890",
            "last_updated": 1765630000.0,
            "last_updated_iso": "2026-12-13T17:40:00+02:00",
        }
        base.update(overrides)
        return base

    def test_core_get_inverter_status_and_snapshot_with_mock(self, tmp_path, monkeypatch):
        from server.core.core import SmartGarage

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(tmp_path / "sg_inv_core"))
        garage = SmartGarage(start_workers=False)

        mock_inv = MagicMock()
        mock_inv.enabled = True
        mock_inv.get_status.return_value = self._sample_inverter_state()
        garage.inverter = mock_inv

        st = garage.get_inverter_status(refresh=True)
        mock_inv.get_status.assert_called_once_with(refresh=True)
        assert st["online"] is True
        assert st["battery_soc"] == 82
        assert st["grid_available"] is True

        snapshot = garage.get_context_snapshot()
        assert "Інвертор: онлайн" in snapshot
        assert "82%" in snapshot
        assert "228.4 В" in snapshot

        # Перевірка shutdown() зупиняє інвертор
        garage.shutdown()
        mock_inv.stop.assert_called_once()

        # Перевірка fallback коли inverter is None
        garage.inverter = None
        fallback = garage.get_inverter_status(refresh=False)
        assert fallback["enabled"] is False
        assert fallback["online"] is False
        assert fallback["grid_available"] is False

    def test_core_inverter_alerts_grid_and_low_battery_hysteresis(self, tmp_path, monkeypatch):
        from server.core.core import SmartGarage

        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(tmp_path / "sg_inv_alerts"))
        garage = SmartGarage(start_workers=False)
        sent_messages: list[str] = []
        monkeypatch.setattr(garage.telegram, "notify_admin", lambda text: sent_messages.append(text))

        # 1. Початковий стан не генерує спаму
        assert garage.evaluate_inverter_alerts(self._sample_inverter_state(grid_available=True, battery_soc=80)) == []
        assert sent_messages == []

        # 2. Зникла мережа 220В -> сповіщення
        alerts_off = garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=False, grid_voltage=0.0, battery_soc=78)
        )
        assert len(alerts_off) == 1
        assert "Зникла мережа 220В" in alerts_off[0]

        # Повторний такий самий стан не дублює
        assert garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=False, grid_voltage=0.0, battery_soc=75)
        ) == []

        # 3. Відновлення 220В (імітуємо зсув часу > 30с для антиспаму)
        garage._last_grid_alert_ts -= 60.0
        alerts_on = garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=True, grid_voltage=230.0, battery_soc=76)
        )
        assert len(alerts_on) == 1
        assert "Мережа 220В відновлена" in alerts_on[0]

        # 4. Низький заряд АКБ <= 20% + гістерезис (+5%)
        alerts_low = garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=True, battery_soc=18, low_battery=True, low_battery_pct=20)
        )
        assert len(alerts_low) == 1
        assert "Низький заряд АКБ" in alerts_low[0]

        # Підйом до 22% (< 25%) не скидає тривогу і не дублює
        assert garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=True, battery_soc=22, low_battery=False, low_battery_pct=20)
        ) == []
        assert garage._low_battery_alert_active is True

        # Підйом до 26% (>= 25%) скидає прапорець гістерезису
        assert garage.evaluate_inverter_alerts(
            self._sample_inverter_state(grid_available=True, battery_soc=26, low_battery=False, low_battery_pct=20)
        ) == []
        assert garage._low_battery_alert_active is False

    def test_telegram_inverter_command_and_status_integration(self, tmp_path, monkeypatch):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text(
            "telegram:\n  enabled: true\n  admin_chat_id: 777\n  admin_pin: '9876'\n",
            encoding="utf-8",
        )

        garage = _make_dummy_garage()
        garage.get_floors_telemetry = lambda: {"basement": {}, "floor2": {}, "floor1": {}}
        inv_state = self._sample_inverter_state()
        garage.get_inverter_status = MagicMock(return_value=inv_state)

        bot = TelegramBot(garage, config_path=cfg_file)
        sent: list[tuple[int, str, dict | None]] = []
        monkeypatch.setattr(
            bot,
            "send_message",
            lambda cid, text, reply_markup=None: sent.append((cid, text, reply_markup)) or True,
        )

        # Перевіряємо наявність кнопки інвертора в головній клавіатурі
        kb = bot._get_main_keyboard()
        flat_buttons = [btn["text"] for row in kb["keyboard"] for btn in row]
        assert "⚡ Інвертор" in flat_buttons

        # 1. Команда /inverter викликає get_inverter_status(refresh=True)
        bot._process_update({"message": {"chat": {"id": 777}, "from": {"username": "owner"}, "text": "/inverter"}})
        garage.get_inverter_status.assert_called_with(refresh=True)
        assert len(sent) == 1
        assert "Гібридний інвертор" in sent[0][1]
        assert "82%" in sent[0][1]
        assert "2000 Вт" in sent[0][1]

        # 2. Аліас "акб" також працює
        sent.clear()
        bot._process_update({"message": {"chat": {"id": 777}, "from": {"username": "owner"}, "text": "акб"}})
        assert len(sent) == 1
        assert "Гібридний інвертор" in sent[0][1]

        # 3. Команда /status включає рядок інвертора
        sent.clear()
        bot._process_update({"message": {"chat": {"id": 777}, "from": {"username": "owner"}, "text": "/status"}})
        assert len(sent) == 1
        assert "⚡ *Інвертор:*" in sent[0][1]
        assert "220В є" in sent[0][1]
        assert "82%" in sent[0][1]


