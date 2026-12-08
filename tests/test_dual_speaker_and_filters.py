"""
tests/test_dual_speaker_and_filters.py — Тести подвійної аудіосистеми (JX-BT / JBL Clip 5),
антиросійського табу, українізації CommandProcessor та VoiceService.
"""

import asyncio
from unittest.mock import MagicMock, patch

import numpy as np

from server.ai.tools import ToolDispatcher
from server.commands.processor import CommandProcessor
from server.devices.bluetooth_speaker import BluetoothSpeakerController
from server.router.router import CommandRouter
from server.services.radio_service import RadioService, is_russian_station
from server.services.ytmusic_service import is_russian_content
from server.voice.service import DEFAULT_API_URL, VoiceService


class _DummyLogger:
    def info(self, *_args, **_kwargs):
        pass

    def warning(self, *_args, **_kwargs):
        pass

    def error(self, *_args, **_kwargs):
        pass

    def debug(self, *_args, **_kwargs):
        pass


class _DummyMemory:
    def __init__(self):
        self.data = {}

    def all(self):
        return dict(self.data)

    def get(self, key):
        return self.data.get(key)

    def set(self, key, val):
        self.data[key] = val

    def delete(self, key):
        self.data.pop(key, None)


class TestDualSpeakerController:
    """Перевірка контракту BluetoothSpeakerController для подвійної аудіосистеми."""

    def test_get_status_includes_top_level_floor_for_both_speakers(self):
        with patch.object(BluetoothSpeakerController, "_auto_detect_active_speaker"), \
             patch.object(BluetoothSpeakerController, "is_connected", return_value=True), \
             patch.object(BluetoothSpeakerController, "is_playing", return_value=False), \
             patch.object(BluetoothSpeakerController, "get_volume", return_value=40):
            spk = BluetoothSpeakerController(mac="00:11:22:33:44:01", name="JX-BT (1-й поверх)")
            spk._stop_watchdog = True
            st_f1 = spk.get_status()
            assert st_f1["floor"] == "floor1"
            assert st_f1["mac"] == "00:11:22:33:44:01"
            assert isinstance(st_f1["speakers"], list)

            spk.set_active_speaker("00:11:22:33:44:02", "Юрій: JBL Clip 5")
            st_gar = spk.get_status()
            assert st_gar["floor"] == "garage"
            assert st_gar["mac"] == "00:11:22:33:44:02"

    def test_config_path_is_dynamic_property_respecting_data_dir(self, tmp_path, monkeypatch):
        with patch.object(BluetoothSpeakerController, "_auto_detect_active_speaker"):
            spk = BluetoothSpeakerController(mac="00:11:22:33:44:01")
            spk._stop_watchdog = True
            custom_dir = tmp_path / "custom_data"
            monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(custom_dir))
            assert spk.config_path == custom_dir / "devices" / "bluetooth_devices.json"

    def test_media_dir_is_dynamic_property_respecting_data_dir(self, tmp_path, monkeypatch):
        with patch.object(BluetoothSpeakerController, "_auto_detect_active_speaker"):
            spk = BluetoothSpeakerController(mac="00:11:22:33:44:01")
            spk._stop_watchdog = True
            custom_dir = tmp_path / "custom_media_root"
            monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(custom_dir))
            assert spk.media_dir == custom_dir / "media"

    def test_switch_speaker_rejects_unknown_name_without_corrupting_mac(self):
        with patch.object(BluetoothSpeakerController, "_auto_detect_active_speaker"), \
             patch.object(BluetoothSpeakerController, "stop") as mock_stop, \
             patch.object(BluetoothSpeakerController, "connect") as mock_connect:
            spk = BluetoothSpeakerController(mac="00:11:22:33:44:01", name="JX-BT (1-й поверх)")
            spk._stop_watchdog = True

            assert spk.switch_speaker("nonexistent_speaker") is False
            assert spk.mac == "00:11:22:33:44:01"
            assert spk.name == "JX-BT (1-й поверх)"
            mock_stop.assert_not_called()
            mock_connect.assert_not_called()

            assert spk.switch_speaker("") is False
            assert spk.mac == "00:11:22:33:44:01"

    def test_playback_methods_block_rf_and_punycode_domains(self):
        with patch.object(BluetoothSpeakerController, "_auto_detect_active_speaker"):
            spk = BluetoothSpeakerController(mac="00:11:22:33:44:01", name="JX-BT (1-й поверх)")
            spk._stop_watchdog = True

            for bad_url in (
                "http://radio.xn--p1ai/live",
                "http://радіо.рф/live",
                "https://stream.radiorecord.ru/rr_128",
                "http://retro.su/stream.mp3",
            ):
                assert spk.play_stream(bad_url, track_title="FM") is False
                assert spk.play_file(bad_url, track_title="FM") is False
                assert spk.play_youtube(bad_url) is False


class TestToolsDualSpeakerAndFilters:
    """Перевірка switch_speaker() та антиросійського табу в ToolDispatcher."""

    def _make_dispatcher(self):
        garage = MagicMock()
        garage.speaker.name = "JX-BT (1-й поверх)"
        garage.speaker.mac = "00:11:22:33:44:02"
        garage.speaker.is_connected.return_value = True
        garage.speaker.switch_speaker.return_value = True
        garage.speaker.play_stream.return_value = True
        garage.speaker.play_youtube.return_value = True
        garage.speaker.play_playlist.return_value = (True, "Український рок", "Трек")
        garage.speaker.get_status.return_value = {"mac": "00:11:22:33:44:02", "floor": "garage"}
        return ToolDispatcher(garage=garage), garage

    def test_play_radio_uses_switch_speaker(self):
        dispatcher, garage = self._make_dispatcher()
        with patch("server.services.radio_service.radio_service.search_stations", return_value=[
            {"name": "Hit FM", "url": "https://online.hitfm.ua/HitFM", "tags": "pop", "country": "UA"}
        ]):
            res = dispatcher.execute("play_radio", {"station": "Hit FM", "speaker": "jx-bt"})
        assert res["success"] is True
        garage.speaker.switch_speaker.assert_called_once_with("00:11:22:33:44:01")
        garage.speaker.play_stream.assert_called_once()

    def test_play_song_uses_switch_speaker(self):
        dispatcher, garage = self._make_dispatcher()
        res = dispatcher.execute("play_song", {"query": "Океан Ельзи - Обійми", "speaker": "jx-bt"})
        assert res["success"] is True
        garage.speaker.switch_speaker.assert_called_once_with("00:11:22:33:44:01")
        garage.speaker.play_youtube.assert_called_once_with("Океан Ельзи - Обійми")

    def test_play_user_playlist_uses_switch_speaker(self):
        dispatcher, garage = self._make_dispatcher()
        res = dispatcher.execute("play_user_playlist", {"playlist": "рок", "speaker": "jbl"})
        assert res["success"] is True
        garage.speaker.switch_speaker.assert_called_once_with("00:11:22:33:44:02")
        garage.speaker.play_playlist.assert_called_once()

    def test_speaker_control_connect_switches_and_status_does_not(self):
        dispatcher, garage = self._make_dispatcher()
        res_st = dispatcher.execute("speaker_control", {"action": "status"})
        assert res_st["success"] is True
        garage.speaker.switch_speaker.assert_not_called()

        res_conn = dispatcher.execute("speaker_control", {"action": "connect", "speaker": "jx-bt"})
        assert res_conn["success"] is True
        garage.speaker.switch_speaker.assert_called_once_with("00:11:22:33:44:01")

    def test_tools_block_russian_queries_before_switching(self):
        dispatcher, garage = self._make_dispatcher()
        res_song = dispatcher.execute("play_song", {"query": "сектор газа", "speaker": "jx-bt"})
        assert res_song["success"] is False
        assert res_song.get("is_blocked") is True
        garage.speaker.switch_speaker.assert_not_called()

        res_radio = dispatcher.execute("play_radio", {"station": "радио", "speaker": "jx-bt"})
        assert res_radio["success"] is False
        assert res_radio.get("is_blocked") is True
        garage.speaker.switch_speaker.assert_not_called()


class TestRussianContentFiltersAndProcessor:
    """Перевірка антиросійського табу (без ёъыэ) та українізації CommandProcessor."""

    def test_is_russian_content_catches_words_without_yo_yeru_e(self):
        for bad in (
            "радио",
            "включи радио хит",
            "песня про любовь",
            "сектор газа",
            "москва",
            "русское радио",
            "руки вверх",
        ):
            assert is_russian_content(bad) is True, f"Має блокуватись: {bad}"

        for good in (
            "яка погода в гаражі",
            "включи радіо хіт фм",
            "Океан Ельзи - Обійми",
            "просто включи пісню",
            "увімкни світло на 2 поверсі",
            "через 1 год вимкни світло",
        ):
            assert is_russian_content(good) is False, f"Хибне блокування: {good}"

    def test_radio_service_filters_russian_stations_by_name_tags_lang_and_domain(self):
        svc = RadioService()
        assert svc.get_top_stations(country_code="RU") == []
        assert svc.search_stations("радио") == []
        assert svc.search_stations("сектор газа") == []

        assert is_russian_station({"name": "Hit FM", "countrycode": "RU", "url": "https://x.com/s"})
        assert is_russian_station({"name": "Шансон Москва", "countrycode": "DE", "url": "https://x.com/s"})
        assert is_russian_station({"name": "FM Stream", "countrycode": "PL", "language": "russian", "url": "https://x.com/s"})
        assert is_russian_station({"name": "Top Radio", "countrycode": "UA", "url": "https://stream.example.ru/live"})
        assert not is_russian_station({"name": "Hit FM", "countrycode": "UA", "tags": "pop", "url": "https://online.hitfm.ua/HitFM"})

        mock_api_data = [
            {"stationuuid": "1", "name": "Русский Хит", "countrycode": "DE", "tags": "pop", "url": "https://de.example/1"},
            {"stationuuid": "2", "name": "Moscow FM", "countrycode": "US", "language": "russian", "url": "https://us.example/2"},
            {"stationuuid": "3", "name": "Stream RU", "countrycode": "LT", "url": "https://radio.example.ru/stream"},
            {"stationuuid": "4", "name": "Київ FM", "countrycode": "UA", "tags": "ukrainian", "url": "https://kyiv.example.ua/fm"},
        ]
        with patch.object(svc, "_fetch_from_mirrors", return_value=mock_api_data):
            results = svc.search_stations("fm", limit=10)
        urls = [r["url"] for r in results]
        assert "https://kyiv.example.ua/fm" in urls
        assert "https://de.example/1" not in urls
        assert "https://us.example/2" not in urls
        assert "https://radio.example.ru/stream" not in urls

    def test_router_and_processor_block_radio_ru_and_use_ukrainian(self):
        mock_speaker = MagicMock()
        mock_speaker.name = "JX-BT (1-й поверх)"
        mock_speaker.switch_speaker.return_value = True
        mock_speaker.play_stream.return_value = True
        mock_speaker.is_playing.return_value = False

        mock_projector = MagicMock()
        mock_projector.is_reachable.return_value = True
        mock_projector.render_and_send_slide.return_value = True

        proc = CommandProcessor(
            _DummyLogger(),
            memory=_DummyMemory(),
            projector=mock_projector,
            esp32=MagicMock(),
            automation=MagicMock(),
            speaker=mock_speaker,
        )
        router = CommandRouter(proc, MagicMock())

        # 1. "радио" блокується табу
        res_ru = router.execute("включи радио")
        assert "табу" in res_ru.lower()

        handled_ru, resp_ru = proc.execute("радио")
        assert handled_ru is True
        assert "табу" in resp_ru.lower()

        # 2. Динамічна назва колонки в гучності (без хардкоду JBL)
        handled_vol, resp_vol = proc.execute("колонка гучність 45")
        assert handled_vol is True
        assert "JX-BT (1-й поверх)" in resp_vol
        assert "JBL" not in resp_vol

        # 3. Перемикання колонки через switch_speaker
        handled_sw, resp_sw = proc.execute("перемкни на jx-bt")
        assert handled_sw is True
        mock_speaker.switch_speaker.assert_called_with(proc.floor1_speaker_mac)

        # 4. Українські відповіді для status/help/remember/forget
        _, st_resp = proc.execute("status")
        assert "штатному режимі" in st_resp
        _, help_resp = proc.execute("help")
        assert "Доступні команди" in help_resp
        _, rem_bad = proc.execute("remember only_key")
        assert "Використання" in rem_bad
        _, rem_ok = proc.execute("remember k1 v1")
        assert "Збережено" in rem_ok
        _, forg_ok = proc.execute("forget k1")
        assert "Видалено" in forg_ok

        # 5. Відсутній GPT-4.1-mini на слайді проектора
        _, slide_resp = proc.execute("project slide")
        assert "Слайд" in slide_resp
        details = mock_projector.render_and_send_slide.call_args.kwargs["details"]
        assert all("GPT-4.1-mini" not in d for d in details)

    def test_voice_service_default_port_5000_and_speak_reply(self):
        assert ":5000/" in DEFAULT_API_URL
        mock_capture = MagicMock()
        mock_synth = MagicMock()
        mock_synth.speak.return_value = True
        svc = VoiceService(audio_capture=mock_capture, synthesizer=mock_synth)
        assert svc.api_url == DEFAULT_API_URL

        ok = asyncio.run(svc._speak_reply("Світло увімкнено"))
        assert ok is True
        mock_synth.speak.assert_called_once_with("Світло увімкнено")
        mock_capture.close.assert_called_once()
        mock_capture.set_muted.assert_any_call(True)
        mock_capture.set_muted.assert_any_call(False)
        assert isinstance(np.zeros(10), np.ndarray)

    def test_ukrainian_homographs_not_blocked_and_russian_bypasses_blocked(self):
        for uk_phrase in (
            "яка погода завтра",
            "я люблю українську музику",
            "мій город",
            "погода",
            "просто",
            "моя родина",
            "маленький гараж",
        ):
            assert is_russian_content(uk_phrase) is False, f"Хибне блокування української фрази: {uk_phrase}"

        for ru_bypass in (
            "радиостанция",
            "авторадио",
            "скажи какая температура",
            "какая погода",
            "какой трек",
            "какое радио",
            "какие новости",
            "поставь трек киш",
            "сколько времени",
            "вруби музыку",
            "включи сектор газа",
            "король и шут",
            "любе",
        ):
            assert is_russian_content(ru_bypass) is True, f"Обхід антиросійського фільтра: {ru_bypass}"

    def test_is_russian_station_blocks_russia_country_and_rf_domains(self):
        assert is_russian_station({"name": "DFM", "country": "Russia", "url": "https://cdn.example.com/dfm.mp3"}) is True
        assert is_russian_station({"name": "DFM", "countrycode": "DE", "country": "Russia", "url": "https://cdn.example.com/dfm.mp3"}) is True
        assert is_russian_station({"name": "RF", "url": "http://radio.xn--p1ai/live"}) is True
        assert is_russian_station({"name": "RF_IDN", "url": "http://радио.рф/live"}) is True
        assert is_russian_station({"name": "RF_UA", "url": "http://радіо.рф/live"}) is True
        assert is_russian_station({"name": "Hit FM", "country": "Ukraine", "countrycode": "UA", "url": "https://online.hitfm.ua/HitFM"}) is False

