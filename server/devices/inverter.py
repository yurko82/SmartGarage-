"""
server/devices/inverter.py — Локальний драйвер гібридного інвертора
за бінарним протоколом LuxPower LXP v5 TCP (порт 8000).
"""
from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from typing import Any

from server.devices_config import get_devices_config
from server.sensors.freshness import format_iso_timestamp

logger = logging.getLogger(__name__)

LXP_HEADER = b"\xa1\x1a"
LXP_HEADER_MAGIC = 0x1AA1  # little-endian uint16 для b"\xa1\x1a"
LXP_PROTO_VERSION = 5
LXP_TCP_TRANSLATED_DATA = 0xC2
LXP_ACTION_REQUEST = 0x00
LXP_ACTION_RESPONSE = 0x01
LXP_FUNC_READ_INPUT = 0x04

DEFAULT_INVERTER_PORT = 8000
DEFAULT_POLL_INTERVAL_SEC = 15.0
DEFAULT_LOW_BATTERY_PCT = 20
DEFAULT_TIMEOUT_SEC = 3.0
GRID_AVAILABLE_VOLTAGE_THRESHOLD = 150.0
MAX_LXP_FRAME_LEN = 4096

_LXP_STATUS_LABELS: dict[int, str] = {
    0x00: "Очікування",
    0x01: "Несправність",
    0x02: "Оновлення ПЗ",
    0x04: "Генерація від сонця",
    0x08: "Заряд від сонця",
    0x0C: "Сонце + заряд АКБ",
    0x10: "Заряд від мережі",
    0x11: "Помилка при заряді від мережі",
    0x14: "Заряд від сонця та мережі",
    0x20: "Живлення від мережі та АКБ",
    0x40: "Резервне живлення (від АКБ)",
    0x80: "Резервне живлення (сонце + АКБ)",
    0x88: "Заряд від сонця в режимі EPS",
}


def crc16_modbus(data: bytes) -> int:
    """Обчислює контрольну суму CRC-16/Modbus (поліном 0xA001)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def get_status_label(status_code: int | None) -> str:
    """Повертає людиночитаний опис статусу інвертора українською."""
    if status_code is None:
        return "Невідомо"
    return _LXP_STATUS_LABELS.get(status_code, f"Режим #{status_code}")


def _to_signed_16(val: int) -> int:
    """Перетворює 16-бітне беззнакове число у знакове."""
    return val - 0x10000 if val >= 0x8000 else val


def _normalize_sn_bytes(sn: str | bytes) -> bytes:
    """Нормалізує серійний номер до рівно 10 ASCII байтів."""
    raw = sn.encode("ascii", errors="ignore") if isinstance(sn, str) else bytes(sn)
    if len(raw) < 10:
        return raw.ljust(10, b"\x00")
    return raw[:10]


def _decode_sn(raw: bytes) -> str:
    """Декодує 10-байтовий серійний номер у рядок без нульових байтів."""
    return raw.rstrip(b"\x00").decode("ascii", errors="replace").strip()


def build_read_input_frame(
    dongle_sn: str | bytes,
    inverter_sn: str | bytes,
    start_reg: int,
    count: int = 40,
) -> bytes:
    """Формує TCP-пакет LuxPower LXP v5 для команди READ_INPUT (0x04)."""
    dongle_bytes = _normalize_sn_bytes(dongle_sn)
    inverter_bytes = _normalize_sn_bytes(inverter_sn)

    data_body = struct.pack(
        "<BB10sHH",
        LXP_ACTION_REQUEST,
        LXP_FUNC_READ_INPUT,
        inverter_bytes,
        start_reg,
        count,
    )
    crc = crc16_modbus(data_body)
    data_frame = data_body + struct.pack("<H", crc)

    # Після 6-байтного заголовка (magic, proto, frame_len) йдуть:
    # addr(1) + tcp_func(1) + dongle_sn(10) + data_len(2) + data_frame
    frame_len = 14 + len(data_frame)
    header = struct.pack(
        "<HHHBB10sH",
        LXP_HEADER_MAGIC,
        LXP_PROTO_VERSION,
        frame_len,
        0x01,
        LXP_TCP_TRANSLATED_DATA,
        dongle_bytes,
        len(data_frame),
    )
    return header + data_frame


def parse_read_input_response(
    frame: bytes,
    expected_start_reg: int,
    expected_count: int = 40,
) -> tuple[int, ...]:
    """Валідує відповідь READ_INPUT (0x04) LXP v5 та повертає кортеж регістрів."""
    if len(frame) < 37:
        raise ValueError(f"Занадто короткий пакет LXP: {len(frame)} байт")

    if frame[:2] != LXP_HEADER:
        raise ValueError(f"Невірний заголовок LXP: {frame[:2].hex()}")

    proto, frame_len = struct.unpack_from("<HH", frame, 2)
    if proto != LXP_PROTO_VERSION:
        raise ValueError(f"Непідтримувана версія протоколу LXP: {proto}")

    if len(frame) < 6 + frame_len:
        raise ValueError(
            f"Неповний фрейм LXP: очікувалося {6 + frame_len} байт, отримано {len(frame)}"
        )

    tcp_func = frame[7]
    if tcp_func != LXP_TCP_TRANSLATED_DATA:
        raise ValueError(f"Неочікувана TCP-функція LXP: 0x{tcp_func:02X}")

    data_len = struct.unpack_from("<H", frame, 18)[0]
    data_frame = frame[20 : 20 + data_len]
    if len(data_frame) < 17:
        raise ValueError(f"Занадто короткий data_frame LXP: {len(data_frame)} байт")

    payload_no_crc = data_frame[:-2]
    received_crc = struct.unpack_from("<H", data_frame, len(data_frame) - 2)[0]
    expected_crc = crc16_modbus(payload_no_crc)
    if received_crc != expected_crc:
        raise ValueError(
            f"Помилка CRC16-Modbus: отримано 0x{received_crc:04X}, очікувалося 0x{expected_crc:04X}"
        )

    device_func = data_frame[1]
    if device_func != LXP_FUNC_READ_INPUT:
        raise ValueError(f"Неочікувана функція пристрою: 0x{device_func:02X}")

    start_reg = struct.unpack_from("<H", data_frame, 12)[0]
    if start_reg != expected_start_reg:
        raise ValueError(
            f"Невідповідність початкового регістра: очікувалося {expected_start_reg}, отримано {start_reg}"
        )

    byte_count = data_frame[14]
    required_bytes = expected_count * 2
    if byte_count < required_bytes or len(data_frame) < 15 + required_bytes + 2:
        raise ValueError(
            f"Недостатньо байт регістрів: byte_count={byte_count}, потрібно {required_bytes}"
        )

    return struct.unpack_from(f"<{expected_count}H", data_frame, 15)


def parse_registers(
    regs_0_39: tuple[int, ...],
    regs_40_79: tuple[int, ...],
    low_battery_pct: int = DEFAULT_LOW_BATTERY_PCT,
) -> dict[str, Any]:
    """Розбирає 80 вхідних регістрів (0..79) у структуровану телеметрію."""
    if len(regs_0_39) < 28 or len(regs_40_79) < 27:
        raise ValueError("Недостатньо регістрів для розбору телеметрії LXP")

    status = int(regs_0_39[0])
    pv1_voltage = round(regs_0_39[1] / 10.0, 1)
    pv2_voltage = round(regs_0_39[2] / 10.0, 1)
    battery_voltage = round(regs_0_39[4] / 10.0, 1)
    battery_soc = int(regs_0_39[5] & 0xFF)

    pv1_power = int(regs_0_39[7])
    pv2_power = int(regs_0_39[8])
    charge_power = int(regs_0_39[10])
    discharge_power = int(regs_0_39[11])

    grid_voltage = round(regs_0_39[12] / 10.0, 1)
    grid_freq = round(regs_0_39[15] / 100.0, 2)
    inv_power = int(regs_0_39[16])
    rec_power = int(regs_0_39[17])

    eps_voltage = round(regs_0_39[20] / 10.0, 1)
    eps_freq = round(regs_0_39[23] / 100.0, 2)
    eps_power = int(regs_0_39[24])

    user_to_grid_power = int(regs_0_39[26])
    grid_to_user_power = int(regs_0_39[27])

    temp_inner = _to_signed_16(int(regs_40_79[64 - 40]))
    temp_rad1 = _to_signed_16(int(regs_40_79[65 - 40]))
    temp_rad2 = _to_signed_16(int(regs_40_79[66 - 40]))

    grid_available = grid_voltage >= GRID_AVAILABLE_VOLTAGE_THRESHOLD
    low_battery = battery_soc <= low_battery_pct

    return {
        "status": status,
        "status_text": get_status_label(status),
        "pv1_voltage": pv1_voltage,
        "pv2_voltage": pv2_voltage,
        "battery_voltage": battery_voltage,
        "battery_soc": battery_soc,
        "pv1_power": pv1_power,
        "pv2_power": pv2_power,
        "charge_power": charge_power,
        "discharge_power": discharge_power,
        "grid_voltage": grid_voltage,
        "grid_freq": grid_freq,
        "inv_power": inv_power,
        "rec_power": rec_power,
        "eps_voltage": eps_voltage,
        "eps_freq": eps_freq,
        "eps_power": eps_power,
        "grid_to_user_power": grid_to_user_power,
        "user_to_grid_power": user_to_grid_power,
        "temp_inner": temp_inner,
        "temp_rad1": temp_rad1,
        "temp_rad2": temp_rad2,
        "grid_available": grid_available,
        "low_battery": low_battery,
    }


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    """Зчитує рівно `size` байтів із TCP-сокета або кидає ConnectionError."""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("З'єднання з інвертором закрито під час читання")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _recv_lxp_frame(sock: socket.socket) -> bytes:
    """Зчитує один повний фрейм LXP v5 TCP."""
    header = _recv_exact(sock, 6)
    if header[:2] != LXP_HEADER:
        raise ValueError(f"Невірний заголовок LXP: {header[:2].hex()}")

    proto, frame_len = struct.unpack_from("<HH", header, 2)
    if proto != LXP_PROTO_VERSION:
        raise ValueError(f"Непідтримувана версія протоколу LXP: {proto}")
    if frame_len < 14 or frame_len > MAX_LXP_FRAME_LEN:
        raise ValueError(f"Неприпустима довжина фрейму LXP: {frame_len}")

    body = _recv_exact(sock, frame_len)
    return header + body


def _read_inverter_config() -> dict[str, Any]:
    """Безпечно зчитує секцію `inverter` з `devices_config`."""
    try:
        cfg = get_devices_config().get("inverter", {})
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


class InverterClient:
    """Потокобезпечний TCP-клієнт гібридного інвертора (LuxPower LXP v5)."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        enabled: bool | None = None,
        poll_interval_sec: float | None = None,
        low_battery_pct: int | None = None,
        timeout: float = DEFAULT_TIMEOUT_SEC,
    ) -> None:
        cfg = _read_inverter_config()

        self.enabled: bool = (
            bool(enabled) if enabled is not None else bool(cfg.get("enabled", False))
        )
        self.host: str = str(host if host is not None else cfg.get("host", "")).strip()
        self.port: int = int(port if port is not None else cfg.get("port", DEFAULT_INVERTER_PORT))
        self.poll_interval_sec: float = float(
            poll_interval_sec
            if poll_interval_sec is not None
            else cfg.get("poll_interval_sec", DEFAULT_POLL_INTERVAL_SEC)
        )
        self.low_battery_pct: int = int(
            low_battery_pct
            if low_battery_pct is not None
            else cfg.get("low_battery_pct", DEFAULT_LOW_BATTERY_PCT)
        )
        self.timeout: float = float(timeout)

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._state: dict[str, Any] = self._build_offline_state(
            error=None if self.enabled else "Інвертор вимкнено в конфігурації"
        )

    def _build_offline_state(self, error: str | None = None) -> dict[str, Any]:
        """Формує базовий офлайн-стан телеметрії."""
        return {
            "enabled": self.enabled,
            "online": False,
            "grid_available": False,
            "low_battery": False,
            "low_battery_pct": self.low_battery_pct,
            "status": None,
            "status_text": "Офлайн" if self.enabled else "Вимкнено",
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
            "error": error,
        }

    def start_polling(self) -> None:
        """Запускає фоновий потік опитування інвертора."""
        if not self.enabled:
            logger.info("InverterClient: інвертор вимкнено, фонове опитування не запускається")
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._poll_loop,
                name="InverterPolling",
                daemon=True,
            )
            self._thread.start()
        logger.info("InverterClient: запущено опитування %s:%s", self.host, self.port)

    def start(self) -> None:
        """Аліас для `start_polling()`."""
        self.start_polling()

    def stop(self) -> None:
        """Зупиняє фоновий потік опитування інвертора."""
        self._stop_event.set()
        thread: threading.Thread | None
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.5)

    def _poll_loop(self) -> None:
        interval = max(1.0, self.poll_interval_sec)
        while not self._stop_event.is_set():
            self.refresh(timeout=self.timeout)
            self._stop_event.wait(interval)

    def _query_once(self, timeout: float) -> dict[str, Any]:
        """Виконує один повний цикл запиту до інвертора по TCP."""
        with socket.create_connection((self.host, self.port), timeout=timeout) as sock:
            sock.settimeout(timeout)

            banner = _recv_lxp_frame(sock)
            if len(banner) < 32:
                raise ValueError(f"Занадто короткий banner LXP: {len(banner)} байт")

            dongle_sn_raw = banner[8:18]
            inverter_sn_raw = banner[22:32]

            req_0 = build_read_input_frame(dongle_sn_raw, inverter_sn_raw, 0, 40)
            sock.sendall(req_0)
            resp_0 = _recv_lxp_frame(sock)
            regs_0_39 = parse_read_input_response(resp_0, expected_start_reg=0, expected_count=40)

            req_40 = build_read_input_frame(dongle_sn_raw, inverter_sn_raw, 40, 40)
            sock.sendall(req_40)
            resp_40 = _recv_lxp_frame(sock)
            regs_40_79 = parse_read_input_response(resp_40, expected_start_reg=40, expected_count=40)

        parsed = parse_registers(regs_0_39, regs_40_79, low_battery_pct=self.low_battery_pct)
        now = time.time()
        parsed.update(
            {
                "enabled": self.enabled,
                "online": True,
                "low_battery_pct": self.low_battery_pct,
                "dongle_sn": _decode_sn(dongle_sn_raw),
                "inverter_sn": _decode_sn(inverter_sn_raw),
                "last_updated": now,
                "last_updated_iso": format_iso_timestamp(now),
                "error": None,
            }
        )
        return parsed

    def refresh(self, timeout: float = DEFAULT_TIMEOUT_SEC) -> bool:
        """Примусово опитує інвертор та оновлює внутрішній стан."""
        if not self.enabled:
            with self._lock:
                self._state = self._build_offline_state(
                    error="Інвертор вимкнено в конфігурації"
                )
            return False

        if not self.host:
            with self._lock:
                self._state = self._build_offline_state(
                    error="Не вказано адресу інвертора (host)"
                )
            return False

        try:
            new_state = self._query_once(timeout=timeout)
            with self._lock:
                self._state = new_state
            return True
        except Exception as exc:
            logger.warning("InverterClient: помилка опитування %s:%s — %s", self.host, self.port, exc)
            with self._lock:
                prev_updated = self._state.get("last_updated")
                prev_updated_iso = self._state.get("last_updated_iso")
                offline_state = self._build_offline_state(error=str(exc))
                offline_state["last_updated"] = prev_updated
                offline_state["last_updated_iso"] = prev_updated_iso
                self._state = offline_state
            return False

    def get_telemetry(self) -> dict[str, Any]:
        """Повертає потокобезпечну копію поточної телеметрії інвертора."""
        with self._lock:
            return dict(self._state)

    def get_status(self, refresh: bool = False, timeout: float = DEFAULT_TIMEOUT_SEC) -> dict[str, Any]:
        """Повертає поточний стан інвертора (з опційним примусовим оновленням)."""
        if refresh:
            self.refresh(timeout=timeout)
        return self.get_telemetry()

    def format_status_text(self) -> str:
        """Формує короткий текстовий звіт про стан інвертора українською мовою."""
        data = self.get_telemetry()
        if not data.get("enabled"):
            return "Інвертор вимкнено в конфігурації."

        if not data.get("online"):
            err = data.get("error")
            if err:
                return f"Інвертор офлайн: {err}."
            return "Інвертор офлайн (немає зв'язку)."

        grid_str = (
            f"є ({data['grid_voltage']} В, {data['grid_freq']} Гц)"
            if data.get("grid_available")
            else "відсутня (0 В)"
        )
        pv_power = (data.get("pv1_power") or 0) + (data.get("pv2_power") or 0)
        load_power = data.get("eps_power") or 0
        chg_power = data.get("charge_power") or 0
        dischg_power = data.get("discharge_power") or 0

        lines = [
            f"Інвертор: {data.get('status_text', 'Онлайн')}",
            f"Мережа 220В: {grid_str}",
            f"АКБ: {data.get('battery_soc')}% ({data.get('battery_voltage')} В)",
        ]
        if data.get("low_battery"):
            lines.append(f"⚠️ Низький заряд АКБ (поріг {data.get('low_battery_pct')}%)!")

        power_parts = [f"Сонце: {pv_power} Вт"]
        if chg_power > 0:
            power_parts.append(f"Заряд: {chg_power} Вт")
        if dischg_power > 0:
            power_parts.append(f"Розряд: {dischg_power} Вт")
        power_parts.append(f"EPS навантаження: {load_power} Вт")
        lines.append(" | ".join(power_parts))

        lines.append(
            f"Температура: корпус {data.get('temp_inner')}°C, "
            f"радіатори {data.get('temp_rad1')}°C / {data.get('temp_rad2')}°C"
        )
        return "\n".join(lines)
