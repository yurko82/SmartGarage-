"""
tests/test_e2e_smartgarage.py — 4-рівневий Opaque-Box E2E набір тестів SmartGarage (M6).

Спроєктовано виключно на основі вимог (ORIGINAL_REQUEST.md, GEMINI.md, PROJECT.md)
через публічні інтерфейси системи (Flask HTTP API, CommandRouter, TelemetryDB,
PresenceManager, AutomationEngine, TelegramBot, generate_climate_chart).
Тести перевіряють цільову специфікацію без підгонки під незакриті дефекти Wave 2 (M1/M5).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.webapp import app, garage

REAL_MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
ALLOWED_TEST_MAC_PREFIXES = ("00:11:22:33:44:", "AA:BB:CC:DD:EE:")
RUSSIAN_CHARS_RE = re.compile(r"[\u0451\u044a\u044b\u044d\u0401\u042a\u042b\u042d]")


def _login_admin(client, pin: str = "9876") -> tuple[str, str]:
    res = client.post(
        "/api/admin/login",
        json={"pin": pin},
        headers={"X-Enforce-Auth": "true"},
    )
    assert res.status_code == 200, f"Не вдалося авторизуватися: {res.get_data(as_text=True)}"
    data = res.get_json()
    assert data["authenticated"] is True
    return data["csrf_token"], data["session_id"]


def _auth_headers(csrf_token: str | None = None, pin: str | None = None) -> dict[str, str]:
    headers = {"X-Enforce-Auth": "true"}
    if csrf_token:
        headers["X-CSRF-Token"] = csrf_token
    if pin:
        headers["X-Admin-PIN"] = pin
    return headers


# ==============================================================================
# TIER 1: FEATURE COVERAGE (Базова працездатність кожної основної фічі)
# ==============================================================================


class TestTier1FeatureCoverage:
    """Tier 1: Happy-path перевірка основних можливостей через зовнішні контракти."""

    def test_e2e_health_and_system_stats(self):
        client = app.test_client()

        health_res = client.get("/health")
        assert health_res.status_code == 200
        assert health_res.get_json() == {"status": "ok"}

        stats_res = client.get("/api/system/stats")
        assert stats_res.status_code == 200
        stats_data = stats_res.get_json()
        assert stats_data["success"] is True
        stats = stats_data["stats"]
        for key in ("cpu_percent", "ram_percent", "disk_percent", "uptime_str"):
            assert key in stats

    def test_e2e_auth_login_csrf_logout_lifecycle(self):
        client = app.test_client()
        csrf_token, session_id = _login_admin(client)
        assert csrf_token
        assert session_id.startswith("web_")

        csrf_res = client.get("/api/csrf")
        assert csrf_res.status_code == 200
        assert csrf_res.get_json()["csrf_token"] == csrf_token

        logout_res = client.post("/api/admin/logout", headers=_auth_headers(csrf_token=csrf_token))
        assert logout_res.status_code == 200
        assert logout_res.get_json()["authenticated"] is False

        csrf_after = client.get("/api/csrf")
        assert csrf_after.status_code == 401

    def test_e2e_garage_state_contract(self):
        client = app.test_client()
        res = client.get("/api/garage/state")
        assert res.status_code == 200
        payload = res.get_json()
        assert payload["success"] is True

        state = payload["state"]
        for key in ("floors", "speaker", "esp32", "rf", "primary_sensor"):
            assert key in state
        assert set(state["floors"].keys()) == {"floor1", "floor2", "basement"}
        assert state["door"] == "unknown"
        assert state["door_installed"] is False
        assert state["gas_installed"] is False

    def test_e2e_esp32_telemetry_x_esp32_key_contract(self):
        """Контракт PROJECT.md #3: сервер приймає X-ESP32-Key для телеметрії."""
        client = app.test_client()
        now = time.time()
        telemetry_payload = {
            "online": True,
            "temperature": 18.4,
            "humidity": 52.0,
            "timestamp": now,
            "nonce": f"t1_{int(now * 1000)}",
            "floors": {
                "floor1": {
                    "name": "1-й поверх (Гараж)",
                    "online": True,
                    "temperature": 18.4,
                    "humidity": 52.0,
                }
            },
        }
        res = client.post(
            "/api/esp32/telemetry",
            json=telemetry_payload,
            headers={
                "X-Enforce-Auth": "true",
                "X-ESP32-Key": "ci_test_esp32_key_12345",
            },
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["success"] is True
        assert data["status"] == "received"

    def test_e2e_relays_light_fan_zones_happy_path(self, monkeypatch):
        client = app.test_client()
        monkeypatch.setattr(garage.esp32, "mode", "mock")
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        res_on = client.post("/api/device/light/state", json={"state": True}, headers=headers)
        assert res_on.status_code == 200
        assert res_on.get_json()["success"] is True
        assert res_on.get_json()["light"] is True

        res_toggle = client.post("/api/device/light/toggle", headers=headers)
        assert res_toggle.status_code == 200
        assert res_toggle.get_json()["success"] is True

        res_fan = client.post("/api/device/fan/toggle", headers=headers)
        assert res_fan.status_code == 200
        assert res_fan.get_json()["success"] is True

        res_zone = client.post(
            "/api/device/zone/control",
            json={"zone": "basement_light", "action": "off"},
            headers=headers,
        )
        assert res_zone.status_code == 200
        assert res_zone.get_json()["success"] is True

        res_zone_off = client.post(
            "/api/device/light/zone/off",
            json={"zone": "floor2_light"},
            headers=headers,
        )
        assert res_zone_off.status_code == 200
        assert res_zone_off.get_json()["success"] is True

    def test_e2e_gate_control_strictly_disabled(self):
        client = app.test_client()
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        for route in ("/api/door/open", "/api/door/close", "/api/device/door/toggle"):
            res = client.post(route, headers=headers)
            assert res.status_code == 200
            data = res.get_json()
            assert data["success"] is False
            assert data["door"] == "unknown"
            assert "вимкнено" in data["error"].lower()

    def test_e2e_three_floor_climate_and_history(self):
        client = app.test_client()
        now = time.time()
        payload = {
            "online": True,
            "timestamp": now,
            "nonce": f"floors_{int(now * 1000)}",
            "floors": {
                "floor1": {"name": "1-й поверх", "online": True, "temperature": 17.5, "humidity": 50.0},
                "floor2": {
                    "name": "2-й поверх",
                    "mac": "00:11:22:33:44:04",
                    "online": True,
                    "temperature": 21.0,
                    "humidity": 46.0,
                    "battery": 88,
                },
                "basement": {
                    "name": "Підвал",
                    "mac": "00:11:22:33:44:03",
                    "online": True,
                    "temperature": 13.2,
                    "humidity": 65.0,
                    "battery": 91,
                },
            },
        }
        post_res = client.post(
            "/api/esp32/telemetry",
            json=payload,
            headers={"X-Enforce-Auth": "true", "X-ESP32-Key": "ci_test_esp32_key_12345"},
        )
        assert post_res.status_code == 200

        floors_res = client.get("/api/sensors/floors")
        assert floors_res.status_code == 200
        floors = floors_res.get_json()["floors"]
        assert floors["floor1"]["current_temperature"] == pytest.approx(17.5, abs=0.1)
        assert floors["floor2"]["current_temperature"] == pytest.approx(21.0, abs=0.1)
        assert floors["basement"]["current_temperature"] == pytest.approx(13.2, abs=0.1)

        hist_res = client.get("/api/telemetry/history?floor=basement&hours=24")
        assert hist_res.status_code == 200
        hist = hist_res.get_json()
        assert hist["success"] is True
        assert len(hist["points"]) >= 1

    def test_e2e_dual_speaker_status_and_switch_contract(self):
        """Контракт PROJECT.md #5: Dual Speaker status містить floor на верхньому рівні та обидві колонки."""
        client = app.test_client()
        csrf, _ = _login_admin(client)

        with (
            patch.object(garage.speaker, "is_connected", return_value=True),
            patch.object(garage.speaker, "is_playing", return_value=False),
            patch.object(garage.speaker, "get_volume", return_value=35),
        ):
            status_res = client.get("/api/speaker/status")
            assert status_res.status_code == 200
            spk = status_res.get_json()["speaker"]
            for required_field in (
                "mac",
                "name",
                "floor",
                "connected",
                "volume",
                "playing",
                "paused",
                "current_track",
                "elapsed_seconds",
                "duration_seconds",
                "upcoming_track",
                "can_seek",
                "autoplay",
                "sink_name",
                "speakers",
            ):
                assert required_field in spk, f"Відсутнє обов'язкове поле '{required_field}' у speaker status"
            assert spk["floor"] in ("floor1", "garage")
            floors_available = {s["floor"] for s in spk["speakers"]}
            assert {"floor1", "garage"}.issubset(floors_available)

        with (
            patch.object(garage.speaker, "disconnect", return_value=True),
            patch.object(garage.speaker, "connect", return_value=True),
            patch.object(garage.speaker, "is_connected", return_value=True),
            patch.object(garage.speaker, "is_playing", return_value=False),
        ):
            sw_res = client.post(
                "/api/speaker/switch",
                json={"mac": "00:11:22:33:44:02"},
                headers=_auth_headers(csrf_token=csrf),
            )
            assert sw_res.status_code == 200
            sw_data = sw_res.get_json()
            assert sw_data["success"] is True
            assert sw_data["mac"] == "00:11:22:33:44:02"

    def test_e2e_radio_ytmusic_tts_endpoints(self):
        client = app.test_client()

        with patch("server.webapp.radio_service.get_top_stations", return_value=[
            {"name": "Країна ФМ", "url": "https://example.org/krainafm", "countrycode": "UA"}
        ]):
            radio_res = client.get("/api/radio/stations?limit=5&country=UA")
            assert radio_res.status_code == 200
            stations = radio_res.get_json()["stations"]
            assert len(stations) == 1
            assert stations[0]["countrycode"] == "UA"

        with patch("server.webapp.ytmusic_service.get_user_playlists", return_value=[
            {"id": "LM", "title": "Улюблені пісні", "is_liked": True, "track_count": 10}
        ]):
            yt_res = client.get("/api/ytmusic/playlists")
            assert yt_res.status_code == 200
            assert yt_res.get_json()["playlists"][0]["id"] == "LM"

        prov_res = client.get("/api/voice/providers")
        assert prov_res.status_code == 200
        assert prov_res.get_json()["success"] is True

        fake_tts_result = MagicMock()
        fake_tts_result.audio_bytes = b"ID3dummy_mp3_bytes"
        fake_tts_result.content_type = "audio/mpeg"
        fake_tts_result.provider = "edge"
        fake_tts_result.voice_id = "uk-UA-PolinaNeural"
        fake_tts_result.fallback_used = False
        fake_tts_result.fallback_reason = None
        fake_tts_result.cached = False

        with patch("server.webapp.tts_manager.synthesize", return_value=fake_tts_result):
            tts_res = client.post("/api/voice/tts", json={"text": "Температура 18 градусів"})
            assert tts_res.status_code == 200
            assert tts_res.data == b"ID3dummy_mp3_bytes"
            assert tts_res.headers.get("X-TTS-Provider") == "edge"

    def test_e2e_presence_and_automation_endpoints(self):
        client = app.test_client()
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        st_res = client.get("/api/presence/status", headers=headers)
        assert st_res.status_code == 200
        assert "present_now" in st_res.get_json()["presence"]

        reg_res = client.post(
            "/api/presence/devices",
            json={"name": "Гість Тест", "role": "guest", "classic_mac": "00:11:22:33:44:99"},
            headers=headers,
        )
        assert reg_res.status_code == 200
        assert reg_res.get_json()["success"] is True

        rules_res = client.get("/api/automation/rules", headers=headers)
        assert rules_res.status_code == 200
        assert isinstance(rules_res.get_json()["rules"], list)

        with patch.object(garage.esp32, "light_on", return_value=True):
            arr_res = client.post("/api/scenarios/arrival", headers=headers)
            assert arr_res.status_code == 200
            assert arr_res.get_json()["success"] is True

        safety_res = client.post("/api/scenarios/safety", headers=headers)
        assert safety_res.status_code == 200
        assert safety_res.get_json()["success"] is False

    def test_e2e_ukrainian_command_routing(self):
        client = app.test_client()
        with patch.object(garage.ai, "chat", return_value=""):
            res = client.post("/command", json={"command": "статус"})
        assert res.status_code == 200
        data = res.get_json()
        assert data["success"] is True
        assert data["response"]
        assert not RUSSIAN_CHARS_RE.search(data["response"])


# ==============================================================================
# TIER 2: BOUNDARY & CORNER CASES (Граничні, негативні та безпекові кейси)
# ==============================================================================


class TestTier2BoundaryAndCornerCases:
    """Tier 2: Перевірка відмов, валідації меж, авторизації та табу."""

    @pytest.mark.parametrize(
        "route,payload",
        [
            ("/api/device/light/toggle", {}),
            ("/api/speaker/switch", {"mac": "00:11:22:33:44:01"}),
            ("/api/presence/devices", {"name": "UnauthGuest"}),
            ("/api/media/control", {"action": "stop"}),
            ("/api/voice/speak", {"text": "Тест"}),
            ("/api/speaker/trigger_pending", {}),
            ("/api/speaker/control", {"action": "pause"}),
        ],
    )
    def test_e2e_auth_enforced_on_all_mutating_endpoints(self, route, payload):
        """Контракт PROJECT.md #17: усі mutating POST-маршрути вимагають @require_auth."""
        client = app.test_client()
        res = client.post(route, json=payload, headers={"X-Enforce-Auth": "true"})
        assert res.status_code == 401, f"Очікувався 401 без авторизації для {route}, отримано {res.status_code}"

    def test_e2e_csrf_and_weak_pin_rejected(self):
        from server.security.auth import verify_pin_secure

        client = app.test_client()
        _login_admin(client)

        # Валідна cookie-сесія без X-CSRF-Token має повертати 403
        no_csrf_res = client.post(
            "/api/device/light/toggle",
            headers={"X-Enforce-Auth": "true"},
        )
        assert no_csrf_res.status_code == 403

        # Слабкі/заборонені PIN-и не мають прийматись
        for weak_pin in ("7777", "0000", "1234", "123"):
            assert verify_pin_secure(weak_pin) is False
            bad_login = client.post("/api/admin/login", json={"pin": weak_pin})
            assert bad_login.status_code == 401

    def test_e2e_telegram_auth_fail_closed_no_auto_admin(self, tmp_path):
        """Контракт PROJECT.md #1: сторонній chat_id НЕ стає адміном до введення PIN."""
        from server.services.telegram_bot import TelegramBot

        cfg_copy = tmp_path / "config.yaml"
        cfg_copy.write_text("telegram:\n  enabled: true\n  admin_pin: '9876'\n", encoding="utf-8")

        bot = TelegramBot(garage, config_path=str(cfg_copy))
        bot.admin_chat_id = None
        bot.admin_pin = "9876"

        sent_messages: list[tuple[int, str]] = []
        bot.send_message = lambda cid, text, **kw: sent_messages.append((cid, text))  # type: ignore[method-assign]

        stranger_update = {
            "update_id": 1001,
            "message": {
                "message_id": 1,
                "chat": {"id": 999888777},
                "from": {"first_name": "Stranger"},
                "text": "статус",
            },
        }
        bot._process_update(stranger_update)

        assert bot.admin_chat_id is None, "TelegramBot зберіг сторонній chat_id без введення PIN!"
        assert sent_messages and "PIN" in sent_messages[-1][1]

    def test_e2e_esp32_telemetry_auth_and_replay_rejection(self):
        client = app.test_client()
        now = time.time()

        # Відсутній ключ
        res_no_key = client.post(
            "/api/esp32/telemetry",
            json={"online": True},
            headers={"X-Enforce-Auth": "true"},
        )
        assert res_no_key.status_code == 401

        # Невірний X-ESP32-Key
        res_bad_key = client.post(
            "/api/esp32/telemetry",
            json={"online": True},
            headers={"X-Enforce-Auth": "true", "X-ESP32-Key": "wrong_key_000"},
        )
        assert res_bad_key.status_code == 401

        auth_hdr = {"X-Enforce-Auth": "true", "X-ESP32-Key": "ci_test_esp32_key_12345"}

        # Застаріла мітка часу
        res_stale = client.post(
            "/api/esp32/telemetry",
            json={"online": True, "timestamp": now - 600},
            headers=auth_hdr,
        )
        assert res_stale.status_code == 400

        # Replay nonce
        nonce = f"replay_{int(now * 1000)}"
        first = client.post(
            "/api/esp32/telemetry",
            json={"online": True, "timestamp": now, "nonce": nonce},
            headers=auth_hdr,
        )
        assert first.status_code == 200

        second = client.post(
            "/api/esp32/telemetry",
            json={"online": True, "timestamp": now, "nonce": nonce},
            headers=auth_hdr,
        )
        assert second.status_code == 400

    @pytest.mark.parametrize(
        "bad_payload",
        [
            ["not", "a", "dict"],
            {"online": True, "temperature": 150.0},
            {"online": True, "temperature": -80.0},
            {"online": True, "humidity": 120.0},
            {"online": True, "humidity": -5.0},
            {"online": True, "battery": 105.0},
            {"online": True, "floors": ["not_a_dict"]},
            {"online": True, "floors": "not_a_dict"},
        ],
    )
    def test_e2e_esp32_telemetry_invalid_floors_and_ranges_return_400(self, bad_payload):
        """Контракт PROJECT.md #13: невалідні діапазони та не-dict floors мають повертати 400, а не 500."""
        client = app.test_client()
        res = client.post(
            "/api/esp32/telemetry",
            json=bad_payload,
            headers={"X-Enforce-Auth": "true", "X-ESP32-Key": "ci_test_esp32_key_12345"},
        )
        assert res.status_code == 400, f"Для {bad_payload!r} очікувався статус 400, отримано {res.status_code}"

    def test_e2e_esp32_offline_ssot_no_emulation(self, monkeypatch):
        """Контракт PROJECT.md #4 (SSOT): при офлайні ESP32 стан реле не емулюється, API повертає 503."""
        client = app.test_client()
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        monkeypatch.setattr(garage.esp32, "mode", "http")
        monkeypatch.setitem(garage.esp32.state, "light", False)
        monkeypatch.setitem(garage.esp32.state, "fan", False)

        with (
            patch.object(garage.esp32, "_send_request", return_value=None),
            patch.object(garage.esp32, "_send_serial_command", return_value=False),
            patch.object(garage.esp32, "_publish_mqtt", return_value=False),
        ):
            assert garage.esp32.light_on() is False
            assert garage.esp32.state["light"] is False

            res_light = client.post("/api/device/light/state", json={"state": True}, headers=headers)
            assert res_light.status_code == 503
            assert res_light.get_json()["success"] is False

            res_toggle = client.post("/api/device/light/toggle", headers=headers)
            assert res_toggle.status_code == 503
            assert res_toggle.get_json()["success"] is False

            res_fan = client.post("/api/device/fan/toggle", headers=headers)
            assert res_fan.status_code == 503
            assert res_fan.get_json()["success"] is False

    def test_e2e_chart_renderer_handles_none_humidity(self):
        """Контракт PROJECT.md #4: None у вологості не ламає generate_climate_chart."""
        from server.storage.chart_renderer import generate_climate_chart

        now = time.time()
        points = [
            {"timestamp": now - 600, "temperature": 14.5, "humidity": None},
            {"timestamp": now - 300, "temperature": 15.0, "humidity": 62.0},
            {"timestamp": now - 60, "temperature": 15.2, "humidity": None},
        ]
        stats = {"current_temp": 15.2, "min_temp": 14.5, "max_temp": 15.2, "avg_temp": 14.9}
        png_bytes = generate_climate_chart(points, stats, floor_title="Підвал", hours=24.0)
        assert png_bytes is not None
        assert png_bytes.startswith(b"\x89PNG")

    def test_e2e_empty_command_ukrainian_error_and_session_hijack_blocked(self):
        client = app.test_client()

        empty_res = client.post("/command", json={"command": ""})
        assert empty_res.status_code == 400
        err_msg = empty_res.get_json()["response"]
        assert "Missing" not in err_msg, "Повідомлення помилки має бути українською (PROJECT.md #17)"

        hijack_res = client.post(
            "/command",
            json={"command": "статус", "session_id": "web_0123456789abcdef"},
        )
        assert hijack_res.status_code == 403

        bad_sid_res = client.post(
            "/command",
            json={"command": "статус", "session_id": "user_192.168.1.1"},
        )
        assert bad_sid_res.status_code == 400

    @pytest.mark.parametrize(
        "ru_prompt",
        [
            "включи свет \u0451лка",
            "с\u044aезд в гараж",
            "муз\u044bка играет",
            "\u044dхо в подвале",
            "включи муз\u044bку по-русски",
            "увімкни російську музику",
            "включи радио",
            "радио рок",
        ],
    )
    def test_e2e_anti_russian_taboo_all_vectors(self, ru_prompt):
        """Контракт GEMINI.md та PROJECT.md #16: будь-яка російська мова/контент (включно з 'радио') блокується."""
        client = app.test_client()
        with patch.object(garage.ai, "chat", return_value="OK"):
            res = client.post("/command", json={"command": ru_prompt})
        assert res.status_code == 200
        reply = res.get_json()["response"]
        assert "табу" in reply.lower(), f"Запит {ru_prompt!r} обійшов табу: {reply!r}"


# ==============================================================================
# TIER 3: CROSS-FEATURE COMBINATIONS (Взаємодія кількох модулів)
# ==============================================================================


class TestTier3CrossFeatureCombinations:
    """Tier 3: Міжмодульні потоки даних та стану."""

    def test_e2e_cross_auth_dual_speaker_deferred_tts_resume(self, tmp_path):
        client = app.test_client()
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        with (
            patch.object(garage.speaker, "disconnect", return_value=True),
            patch.object(garage.speaker, "connect", return_value=True),
            patch.object(garage.speaker, "is_connected", return_value=True),
            patch.object(garage.speaker, "is_playing", return_value=False),
        ):
            sw1 = client.post("/api/speaker/switch", json={"mac": "00:11:22:33:44:02"}, headers=headers)
            assert sw1.status_code == 200
            assert sw1.get_json()["mac"] == "00:11:22:33:44:02"

            # Імітуємо відкладене відтворення під час відповіді /command -> TTS -> trigger_pending
            garage.speaker.defer_playback(
                lambda: garage.speaker.play_stream("https://stream.example.org/ua", track_title="Радіо Рокс"),
                6.0,
            )
            with patch.object(garage.ai, "chat", return_value=""):
                cmd_res = client.post("/command", json={"command": "статус"})
            assert cmd_res.status_code == 200
            assert cmd_res.get_json()["deferred_playback"] is True

            with patch.object(garage.speaker, "play_stream", return_value=True) as mock_stream:
                trig_res = client.post("/api/speaker/trigger_pending", headers=headers)
                assert trig_res.status_code == 200
                assert trig_res.get_json()["triggered"] is True
                mock_stream.assert_called_once()

            sw2 = client.post("/api/speaker/switch", json={"mac": "00:11:22:33:44:01"}, headers=headers)
            assert sw2.status_code == 200
            assert sw2.get_json()["mac"] == "00:11:22:33:44:01"

        # Перевірка, що audit.log записався в ізольований tmp_path і не містить PIN
        from server.security.audit import AUDIT_LOG_FILE

        assert Path(AUDIT_LOG_FILE).exists()
        audit_text = Path(AUDIT_LOG_FILE).read_text(encoding="utf-8")
        assert "9876" not in audit_text

    def test_e2e_cross_telemetry_db_freshness_and_chart(self):
        from server.storage.chart_renderer import generate_climate_chart

        client = app.test_client()
        now = time.time()
        hdr = {"X-Enforce-Auth": "true", "X-ESP32-Key": "ci_test_esp32_key_12345"}

        # 1. Свіжі онлайн дані надходять з ESP32
        fresh_res = client.post(
            "/api/esp32/telemetry",
            json={
                "online": True,
                "timestamp": now,
                "nonce": f"fresh_{int(now * 1000)}",
                "floors": {
                    "basement": {
                        "name": "Підвал",
                        "mac": "00:11:22:33:44:03",
                        "online": True,
                        "temperature": 14.2,
                        "humidity": 63.0,
                        "battery": 95,
                    }
                },
            },
            headers=hdr,
        )
        assert fresh_res.status_code == 200

        floors_online = client.get("/api/sensors/floors").get_json()["floors"]
        assert floors_online["basement"]["online"] is True
        assert floors_online["basement"]["current_temperature"] == pytest.approx(14.2, abs=0.1)

        # 2. Наступний офлайн пакет зберігає last_known_temperature і не затирає історію
        stale_res = client.post(
            "/api/esp32/telemetry",
            json={
                "online": True,
                "timestamp": now + 1,
                "nonce": f"stale_{int(now * 1000)}",
                "floors": {
                    "basement": {
                        "name": "Підвал",
                        "mac": "00:11:22:33:44:03",
                        "online": False,
                        "temperature": None,
                    }
                },
            },
            headers=hdr,
        )
        assert stale_res.status_code == 200

        floors_after = client.get("/api/sensors/floors").get_json()["floors"]
        assert floors_after["basement"]["last_known_temperature"] == pytest.approx(14.2, abs=0.1)

        hist = client.get("/api/telemetry/history?floor=basement&hours=24").get_json()
        assert len(hist["points"]) >= 1
        png = generate_climate_chart(hist["points"], hist["stats"], floor_title="Підвал", hours=24.0)
        assert png is not None and png.startswith(b"\x89PNG")

    def test_e2e_cross_presence_departure_light_alert_and_automation(self, monkeypatch):
        """Контракт PROJECT.md #3: сповіщення при відході зі світлом без згадки 'закрий ворота'."""
        alerts: list[str] = []
        monkeypatch.setattr(garage.telegram, "notify_admin", lambda text: alerts.append(text))
        monkeypatch.setattr(garage.esp32, "mode", "mock")
        garage.esp32.light_on()

        with garage.presence._lock:
            garage.presence._ensure_defaults()
            if "owner_phone" in garage.presence.devices:
                garage.presence.devices["owner_phone"]["status"] = "present"
                garage.presence.devices["owner_phone"]["last_seen"] = time.time() - 1000

        # Емулюємо спрацювання події DEPARTED для власника
        cb = garage.presence.event_callback
        assert cb is not None
        cb({
            "event": "DEPARTED",
            "device_id": "owner_phone",
            "person_name": "Власник Гаража",
            "role": "owner",
            "proximity": "away",
            "source": "ble",
        })

        assert len(alerts) == 1
        assert "світло" in alerts[0].lower()
        assert "закрий ворота" not in alerts[0].lower()

        ok, msg = garage.automation.scenario_departure()
        assert ok is True
        assert garage.esp32.state["light"] is False
        assert "вимкнено" in msg.lower()

    def test_e2e_cross_voice_command_queue_no_double_execution(self):
        client = app.test_client()
        csrf, _ = _login_admin(client)
        # Очищаємо залишок черги перед перевіркою
        if garage.voice_queue._async_queue is not None:
            while not garage.voice_queue._async_queue.empty():
                garage.voice_queue._async_queue.get_nowait()

        before_stats = garage.voice_queue.get_stats()["total_received"]

        with (
            patch.object(garage.ai, "chat", return_value="У гаражі 18 градусів, світло вимкнено."),
            patch.object(garage.telegram, "send_message", return_value=True),
        ):
            res = client.post(
                "/api/voice/command",
                json={"command": "яка температура в гаражі", "source": "voice"},
                headers=_auth_headers(csrf_token=csrf),
            )
        assert res.status_code == 200
        data = res.get_json()
        assert data["success"] is True
        assert "18 градусів" in data["response"]

        after_stats = garage.voice_queue.get_stats()
        assert after_stats["total_received"] == before_stats + 1
        assert after_stats["recent_history"][-1]["text"] == "яка температура в гаражі"
        queued_item = garage.voice_queue._async_queue.get_nowait()
        assert queued_item.metadata.get("executed") is True


# ==============================================================================
# TIER 4: REAL-WORLD APPLICATION SCENARIOS (Повні життєві сценарії)
# ==============================================================================


class TestTier4RealWorldScenarios:
    """Tier 4: Наскрізні сценарії експлуатації SmartGarage."""

    def test_e2e_scenario_owner_arrival_full_cycle(self, monkeypatch):
        client = app.test_client()
        monkeypatch.setattr(garage.esp32, "mode", "mock")
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        # 1. Приїзд авто -> сценарій arrival вмикає освітлення
        arr_res = client.post("/api/scenarios/arrival", headers=headers)
        assert arr_res.status_code == 200
        assert arr_res.get_json()["success"] is True

        # 2. Надходження телеметрії від ESP32
        now = time.time()
        tel_res = client.post(
            "/api/esp32/telemetry",
            json={
                "online": True,
                "light": True,
                "timestamp": now,
                "nonce": f"arrival_{int(now * 1000)}",
                "floors": {
                    "basement": {
                        "name": "Підвал",
                        "mac": "00:11:22:33:44:03",
                        "online": True,
                        "temperature": 12.8,
                        "humidity": 68.0,
                    }
                },
            },
            headers={"X-Enforce-Auth": "true", "X-ESP32-Key": "ci_test_esp32_key_12345"},
        )
        assert tel_res.status_code == 200

        # 3. Перевірка єдиного стану гаража та історії
        state = client.get("/api/garage/state").get_json()["state"]
        assert state["floors"]["basement"]["current_temperature"] == pytest.approx(12.8, abs=0.1)
        hist = client.get("/api/telemetry/history?floor=basement&hours=24").get_json()
        assert len(hist["points"]) >= 1

    def test_e2e_scenario_garage_to_floor1_audio_handoff(self):
        client = app.test_client()
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        with (
            patch.object(garage.speaker, "disconnect", return_value=True),
            patch.object(garage.speaker, "connect", return_value=True),
            patch.object(garage.speaker, "is_connected", return_value=True),
            patch.object(garage.speaker, "play_youtube", return_value=True),
            patch.object(garage.speaker, "is_playing", return_value=True),
            patch.object(garage.speaker, "get_volume", return_value=40),
        ):
            # Робота в гаражі на JBL Clip 5
            sw_garage = client.post("/api/speaker/switch", json={"mac": "00:11:22:33:44:02"}, headers=headers)
            assert sw_garage.status_code == 200

            play_res = client.post(
                "/api/speaker/play",
                json={"mac": "00:11:22:33:44:02", "query": "Океан Ельзи"},
                headers=headers,
            )
            assert play_res.status_code == 200
            assert play_res.get_json()["success"] is True

            # Перехід на 1-й поверх (JX-BT)
            sw_floor1 = client.post("/api/speaker/switch", json={"mac": "00:11:22:33:44:01"}, headers=headers)
            assert sw_floor1.status_code == 200
            assert sw_floor1.get_json()["mac"] == "00:11:22:33:44:01"

            status = client.get("/api/speaker/status").get_json()["speaker"]
            assert status["mac"] == "00:11:22:33:44:01"
            assert status["floor"] == "floor1"

    def test_e2e_scenario_evening_departure_and_security_audit(self, monkeypatch):
        client = app.test_client()
        monkeypatch.setattr(garage.esp32, "mode", "mock")
        csrf, _ = _login_admin(client)
        headers = _auth_headers(csrf_token=csrf)

        garage.esp32.light_on()
        garage.esp32.fan_on()

        night_res = client.post("/api/scenarios/night", headers=headers)
        assert night_res.status_code == 200
        assert night_res.get_json()["success"] is True
        assert garage.esp32.state["light"] is False
        assert garage.esp32.state["fan"] is False

        # Ворота заблоковані завжди
        door_res = client.post("/api/door/open", headers=headers)
        assert door_res.get_json()["success"] is False

        # Завершення сесії та перевірка блокування
        logout_res = client.post("/api/admin/logout", headers=headers)
        assert logout_res.status_code == 200

        blocked = client.post(
            "/api/device/light/toggle",
            headers={"X-Enforce-Auth": "true"},
        )
        assert blocked.status_code == 401

    def test_e2e_scenario_clean_clone_no_devices_yaml_and_no_real_mac_leak(self, tmp_path, monkeypatch):
        """Перевіряє роботу без config/devices.yaml (fallback на .example) та відсутність витоків реальних MAC."""
        import server.devices_config as dev_cfg_mod

        missing_devices_yaml = tmp_path / "nonexistent_devices.yaml"
        monkeypatch.setattr(dev_cfg_mod, "DEVICES_CONFIG_FILE", missing_devices_yaml)
        dev_cfg_mod.reload_devices_config()

        speakers = dev_cfg_mod.get_configured_speakers_list()
        assert len(speakers) == 2

        client = app.test_client()
        state_text = json.dumps(client.get("/api/garage/state").get_json(), ensure_ascii=False)
        floors_text = json.dumps(client.get("/api/sensors/floors").get_json(), ensure_ascii=False)
        speaker_text = json.dumps(client.get("/api/speaker/status").get_json(), ensure_ascii=False)

        for blob in (state_text, floors_text, speaker_text):
            for mac in REAL_MAC_RE.findall(blob):
                assert mac.upper().startswith(ALLOWED_TEST_MAC_PREFIXES), (
                    f"Виявлено не-шаблонний MAC у публічному API: {mac}"
                )

    def test_e2e_squad_hq_page_state_and_board_hermeticity(self):
        """Наскрізна перевірка арени /squad, /api/squad/state (6 ботів) та герметичності .agents/board/."""
        import hashlib

        from server.utils.paths import REPO_ROOT, get_data_dir, get_squad_board_dir
        from server.utils.squad_board import append_squad_event

        real_board_dir = REPO_ROOT / ".agents" / "board"

        def _snapshot_dir(target: Path) -> dict[str, str]:
            if not target.exists():
                return {}
            snap: dict[str, str] = {}
            for item in sorted(target.rglob("*")):
                if item.is_file():
                    snap[str(item.relative_to(target))] = hashlib.sha256(item.read_bytes()).hexdigest()
            return snap

        real_before = _snapshot_dir(real_board_dir)

        isolated_board_dir = get_squad_board_dir()
        assert isolated_board_dir.resolve() != real_board_dir.resolve()
        assert isolated_board_dir == get_data_dir() / ".agents" / "board"

        client = app.test_client()

        # 1. Публічна сторінка /squad віддає 200, no-cache заголовки та чисту українську розмітку
        page_res = client.get("/squad")
        assert page_res.status_code == 200
        assert "no-store" in page_res.headers.get("Cache-Control", "")
        html_body = page_res.get_data(as_text=True)
        assert "/static/css/squad.css" in html_body
        assert "/static/js/squad.js" in html_body
        assert not RUSSIAN_CHARS_RE.search(html_body)

        # 2. Базовий JSON /api/squad/state повертає success: True, garage-знімок і всіх 6 ботів бригади
        state_res = client.get("/api/squad/state")
        assert state_res.status_code == 200
        payload = state_res.get_json()
        assert payload["success"] is True
        expected_bots = {
            "sg-core",
            "sg-hardware",
            "sg-voice-audio",
            "sg-web-ui",
            "sg-config-ops",
            "sg-qa-auditor",
        }
        bots = payload["bots"]
        assert len(bots) == 6
        assert {b["id"] for b in bots} == expected_bots
        assert isinstance(payload["contracts"], list)
        assert isinstance(payload["live_events"], list)
        for g_key in ("esp32_online", "door", "light", "llm_model"):
            assert g_key in payload["garage"]
        assert not RUSSIAN_CHARS_RE.search(json.dumps(payload, ensure_ascii=False))

        # 3. Запис карток, контрактів і подій у ізольованому середовищі відображається в API,
        #    але реальна директорія .agents/board/ лишається 100% незмінною.
        (isolated_board_dir / "sg-qa-auditor.md").write_text(
            "# Картка суббота: `sg-qa-auditor`\n\n"
            "- **Напрямок**: ВТК якості\n"
            "- **Статус**: `WORKING`\n"
            "- **Поточне / Останнє завдання**: E2E ревізія арени /squad\n",
            encoding="utf-8",
        )
        (isolated_board_dir / "CONTRACTS_SYNC.md").write_text(
            "### [2026-12-04 20:15] `sg-qa-auditor` -> `УСІ СУББОТИ` | Герметичність /squad\n"
            "- Перевірено ізоляцію SMARTGARAGE_DATA_DIR для штабу субботів.\n",
            encoding="utf-8",
        )
        created_evt = append_squad_event(
            from_bot="sg-qa-auditor",
            to_bot="coordinator",
            text="Герметичність .agents/board підтверджено у E2E!",
            kind="qa",
        )

        updated_payload = client.get("/api/squad/state").get_json()
        assert updated_payload["success"] is True
        qa_bot = next(b for b in updated_payload["bots"] if b["id"] == "sg-qa-auditor")
        assert qa_bot["status"] == "WORKING"
        assert qa_bot["task"] == "E2E ревізія арени /squad"
        assert any(c["topic"] == "Герметичність /squad" for c in updated_payload["contracts"])
        assert any(e["id"] == created_evt["id"] for e in updated_payload["live_events"])

        real_after = _snapshot_dir(real_board_dir)
        assert real_before == real_after, (
            "ПОРУШЕННЯ ГЕРМЕТИЧНОСТІ: реальна директорія .agents/board/ була змінена під час E2E-тесту!"
        )

