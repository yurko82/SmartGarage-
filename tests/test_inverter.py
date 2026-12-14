"""
tests/test_inverter.py — Герметичні юніт-тести драйвера інвертора LuxPower LXP v5 TCP.
"""
from __future__ import annotations

import struct
from unittest.mock import patch

import pytest

from server.devices.inverter import (
    LXP_ACTION_RESPONSE,
    LXP_FUNC_READ_INPUT,
    LXP_HEADER,
    LXP_PROTO_VERSION,
    LXP_TCP_TRANSLATED_DATA,
    InverterClient,
    build_read_input_frame,
    crc16_modbus,
    parse_read_input_response,
    parse_registers,
)

FAKE_DONGLE_SN = b"BA12345678"
FAKE_INVERTER_SN = b"1234567890"


def _build_synthetic_banner(
    dongle_sn: bytes = FAKE_DONGLE_SN,
    inverter_sn: bytes = FAKE_INVERTER_SN,
) -> bytes:
    """Формує синтетичний LXP v5 banner (READ_HOLD відповідь при підключенні)."""
    payload = b"\x00" * 160
    data_body = struct.pack(
        "<BB10sHH",
        LXP_ACTION_RESPONSE,
        0x03,
        inverter_sn,
        0,
        len(payload),
    ) + payload
    crc = crc16_modbus(data_body)
    data_frame = data_body + struct.pack("<H", crc)
    frame_len = 14 + len(data_frame)
    header = struct.pack(
        "<HHHBB10sH",
        0x1AA1,
        LXP_PROTO_VERSION,
        frame_len,
        0x01,
        LXP_TCP_TRANSLATED_DATA,
        dongle_sn,
        len(data_frame),
    )
    return header + data_frame


def _build_synthetic_read_input_response(
    start_reg: int,
    regs: list[int],
    dongle_sn: bytes = FAKE_DONGLE_SN,
    inverter_sn: bytes = FAKE_INVERTER_SN,
    corrupt_crc: bool = False,
) -> bytes:
    """Формує синтетичну відповідь READ_INPUT (0x04) LXP v5."""
    byte_count = len(regs) * 2
    reg_bytes = struct.pack(f"<{len(regs)}H", *regs)
    data_body = (
        struct.pack(
            "<BB10sHB",
            LXP_ACTION_RESPONSE,
            LXP_FUNC_READ_INPUT,
            inverter_sn,
            start_reg,
            byte_count,
        )
        + reg_bytes
    )
    crc = crc16_modbus(data_body)
    if corrupt_crc:
        crc ^= 0xFFFF
    data_frame = data_body + struct.pack("<H", crc)
    frame_len = 14 + len(data_frame)
    header = struct.pack(
        "<HHHBB10sH",
        0x1AA1,
        LXP_PROTO_VERSION,
        frame_len,
        0x01,
        LXP_TCP_TRANSLATED_DATA,
        dongle_sn,
        len(data_frame),
    )
    return header + data_frame


class _FakeSocket:
    """Імітація TCP-сокета з підтримкою фрагментованого читання."""

    def __init__(self, rx_frames: list[bytes], chunk_size: int = 4096) -> None:
        self._stream = b"".join(rx_frames)
        self._pos = 0
        self._chunk_size = chunk_size
        self.sent_frames: list[bytes] = []
        self.timeout: float | None = None
        self.closed = False

    def settimeout(self, timeout: float | None) -> None:
        self.timeout = timeout

    def sendall(self, data: bytes) -> None:
        self.sent_frames.append(data)

    def recv(self, size: int) -> bytes:
        if self._pos >= len(self._stream):
            return b""
        take = min(size, self._chunk_size, len(self._stream) - self._pos)
        chunk = self._stream[self._pos : self._pos + take]
        self._pos += take
        return chunk

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _FakeSocket:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


def _sample_regs_0_39() -> list[int]:
    regs = [0] * 40
    regs[0] = 0x10  # Заряд від мережі
    regs[1] = 315   # pv1_voltage = 31.5 V
    regs[2] = 284   # pv2_voltage = 28.4 V
    regs[4] = 528   # battery_voltage = 52.8 V
    regs[5] = 85 | (99 << 8)  # battery_soc = 85%
    regs[7] = 450   # pv1_power = 450 W
    regs[8] = 320   # pv2_power = 320 W
    regs[10] = 600  # charge_power = 600 W
    regs[11] = 0    # discharge_power = 0 W
    regs[12] = 2285 # grid_voltage = 228.5 V
    regs[15] = 5002 # grid_freq = 50.02 Hz
    regs[16] = 120  # inv_power = 120 W
    regs[17] = 710  # rec_power = 710 W
    regs[20] = 2280 # eps_voltage = 228.0 V
    regs[23] = 5000 # eps_freq = 50.00 Hz
    regs[24] = 340  # eps_power = 340 W
    regs[26] = 0    # user_to_grid_power = 0 W
    regs[27] = 410  # grid_to_user_power = 410 W
    return regs


def _sample_regs_40_79() -> list[int]:
    regs = [0] * 40
    regs[64 - 40] = 24  # temp_inner = 24°C
    regs[65 - 40] = 31  # temp_rad1 = 31°C
    regs[66 - 40] = 42  # temp_rad2 = 42°C
    return regs


def test_crc16_modbus_standard_vector() -> None:
    assert crc16_modbus(b"123456789") == 0x4B37


def test_build_and_parse_read_input_frame() -> None:
    frame = build_read_input_frame(FAKE_DONGLE_SN, FAKE_INVERTER_SN, start_reg=0, count=40)
    assert frame[:2] == LXP_HEADER
    proto, frame_len = struct.unpack_from("<HH", frame, 2)
    assert proto == LXP_PROTO_VERSION
    assert len(frame) == 6 + frame_len
    assert frame[7] == LXP_TCP_TRANSLATED_DATA
    assert frame[8:18] == FAKE_DONGLE_SN
    assert frame[21] == LXP_FUNC_READ_INPUT
    assert frame[22:32] == FAKE_INVERTER_SN

    regs = _sample_regs_0_39()
    resp = _build_synthetic_read_input_response(0, regs)
    parsed = parse_read_input_response(resp, expected_start_reg=0, expected_count=40)
    assert parsed == tuple(regs)


def test_parse_read_input_rejects_bad_crc_and_wrong_register() -> None:
    regs = _sample_regs_0_39()
    bad_crc_resp = _build_synthetic_read_input_response(0, regs, corrupt_crc=True)
    with pytest.raises(ValueError, match="CRC16"):
        parse_read_input_response(bad_crc_resp, expected_start_reg=0, expected_count=40)

    wrong_reg_resp = _build_synthetic_read_input_response(40, regs)
    with pytest.raises(ValueError, match="початкового регістра"):
        parse_read_input_response(wrong_reg_resp, expected_start_reg=0, expected_count=40)


def test_parse_registers_all_fields_and_signed_temps() -> None:
    r0 = _sample_regs_0_39()
    r40 = _sample_regs_40_79()
    # Від'ємна температура -5°C у 16-бітному доповняльному коді
    r40[64 - 40] = 0x10000 - 5

    data = parse_registers(tuple(r0), tuple(r40), low_battery_pct=20)
    assert data["status"] == 0x10
    assert data["status_text"] == "Заряд від мережі"
    assert data["pv1_voltage"] == 31.5
    assert data["pv2_voltage"] == 28.4
    assert data["battery_voltage"] == 52.8
    assert data["battery_soc"] == 85
    assert data["pv1_power"] == 450
    assert data["pv2_power"] == 320
    assert data["charge_power"] == 600
    assert data["discharge_power"] == 0
    assert data["grid_voltage"] == 228.5
    assert data["grid_freq"] == 50.02
    assert data["inv_power"] == 120
    assert data["rec_power"] == 710
    assert data["eps_voltage"] == 228.0
    assert data["eps_freq"] == 50.0
    assert data["eps_power"] == 340
    assert data["user_to_grid_power"] == 0
    assert data["grid_to_user_power"] == 410
    assert data["temp_inner"] == -5
    assert data["temp_rad1"] == 31
    assert data["temp_rad2"] == 42
    assert data["grid_available"] is True
    assert data["low_battery"] is False


def test_grid_available_threshold_and_low_battery() -> None:
    r0 = _sample_regs_0_39()
    r40 = _sample_regs_40_79()

    r0[12] = 1499  # 149.9 V < 150.0 V
    r0[5] = 18     # 18% <= 20%
    data = parse_registers(tuple(r0), tuple(r40), low_battery_pct=20)
    assert data["grid_available"] is False
    assert data["low_battery"] is True

    r0[12] = 1500  # 150.0 V >= 150.0 V
    data_edge = parse_registers(tuple(r0), tuple(r40), low_battery_pct=20)
    assert data_edge["grid_available"] is True


def test_inverter_client_refresh_with_fragmented_socket() -> None:
    banner = _build_synthetic_banner()
    resp_0 = _build_synthetic_read_input_response(0, _sample_regs_0_39())
    resp_40 = _build_synthetic_read_input_response(40, _sample_regs_40_79())
    fake_sock = _FakeSocket([banner, resp_0, resp_40], chunk_size=13)

    client = InverterClient(host="192.0.2.100", port=8000, enabled=True, low_battery_pct=20)
    with patch("server.devices.inverter.socket.create_connection", return_value=fake_sock):
        ok = client.refresh(timeout=2.0)

    assert ok is True
    assert len(fake_sock.sent_frames) == 2
    assert fake_sock.closed is True

    telemetry = client.get_telemetry()
    assert telemetry["online"] is True
    assert telemetry["enabled"] is True
    assert telemetry["error"] is None
    assert telemetry["dongle_sn"] == "BA12345678"
    assert telemetry["inverter_sn"] == "1234567890"
    assert telemetry["grid_available"] is True
    assert telemetry["grid_voltage"] == 228.5
    assert telemetry["battery_soc"] == 85
    assert telemetry["temp_rad2"] == 42
    assert isinstance(telemetry["last_updated"], float)
    assert telemetry["last_updated_iso"] is not None

    status_text = client.format_status_text()
    assert "Заряд від мережі" in status_text
    assert "228.5 В" in status_text
    assert "85%" in status_text
    assert "770 Вт" in status_text  # 450 + 320


def test_inverter_client_offline_and_disabled() -> None:
    disabled = InverterClient(host="192.0.2.100", port=8000, enabled=False)
    with patch("server.devices.inverter.socket.create_connection") as mock_conn:
        assert disabled.refresh() is False
        mock_conn.assert_not_called()
    t_dis = disabled.get_telemetry()
    assert t_dis["online"] is False
    assert t_dis["grid_available"] is False
    assert "вимкнено" in disabled.format_status_text().lower()

    offline = InverterClient(host="192.0.2.100", port=8000, enabled=True)
    with patch(
        "server.devices.inverter.socket.create_connection",
        side_effect=TimeoutError("timed out"),
    ):
        assert offline.refresh(timeout=0.5) is False

    t_off = offline.get_telemetry()
    assert t_off["online"] is False
    assert t_off["grid_available"] is False
    assert "timed out" in (t_off["error"] or "")
    assert "офлайн" in offline.format_status_text().lower()


def test_inverter_client_low_battery_warning_in_text() -> None:
    r0 = _sample_regs_0_39()
    r0[0] = 0x40
    r0[5] = 15
    r0[12] = 0
    r40 = _sample_regs_40_79()

    fake_sock = _FakeSocket(
        [
            _build_synthetic_banner(),
            _build_synthetic_read_input_response(0, r0),
            _build_synthetic_read_input_response(40, r40),
        ]
    )
    client = InverterClient(host="192.0.2.100", port=8000, enabled=True, low_battery_pct=20)
    with patch("server.devices.inverter.socket.create_connection", return_value=fake_sock):
        assert client.refresh() is True

    text = client.format_status_text()
    assert "Резервне живлення" in text
    assert "відсутня (0 В)" in text
    assert "Низький заряд АКБ" in text


def test_inverter_client_polling_lifecycle() -> None:
    client = InverterClient(
        host="192.0.2.100",
        port=8000,
        enabled=True,
        poll_interval_sec=60.0,
    )
    with patch.object(client, "refresh", return_value=False) as mock_refresh:
        client.start_polling()
        assert client._thread is not None
        assert client._thread.is_alive()
        client.stop()
        assert client._thread is None
        assert mock_refresh.call_count >= 1
