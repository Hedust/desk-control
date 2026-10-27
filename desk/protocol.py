"""LINAK "Desk Control" BLE protocol (DPG panels, e.g. DPG1C / DPG1I).

Reference: https://github.com/rhyst/linak-controller
Heights on the wire are in 0.1 mm above the desk's lowest position (base height).
"""

import struct

SVC_CONTROL = "99fa0001-338a-1024-8a49-009c0215f78a"
CHR_COMMAND = "99fa0002-338a-1024-8a49-009c0215f78a"
CHR_DPG = "99fa0011-338a-1024-8a49-009c0215f78a"
CHR_HEIGHT = "99fa0021-338a-1024-8a49-009c0215f78a"  # reference output: height + speed
CHR_TARGET = "99fa0031-338a-1024-8a49-009c0215f78a"  # reference input: target height

CMD_DOWN = 0x46
CMD_UP = 0x47
CMD_WAKEUP = 0xFE
CMD_STOP = 0xFF

DPG_GET_CAPABILITIES = 0x80
DPG_BASE_OFFSET = 0x81
DPG_USER_ID = 0x86

# Raw position range the controller accepts (0 .. 6553.5 mm above base).
RAW_MAX = 0xFFFF


def command(cmd: int) -> bytes:
    return struct.pack("BB", cmd, 0)


def decode_height_speed(data: bytes) -> tuple[int, int]:
    """-> (raw height in 0.1 mm above base, speed in 0.01 mm/s)."""
    return struct.unpack("<Hh", bytes(data[:4]))


def encode_target(raw: int) -> bytes:
    return struct.pack("<H", max(0, min(RAW_MAX, int(raw))))


def raw_to_mm(raw: int, base_mm: float) -> float:
    return base_mm + raw / 10


def mm_to_raw(mm: float, base_mm: float) -> int:
    return round((mm - base_mm) * 10)


def dpg_read(cmd: int) -> bytes:
    return struct.pack("BBB", 0x7F, cmd, 0)


def dpg_write(cmd: int, payload: bytes) -> bytes:
    return struct.pack("BBB", 0x7F, cmd, 0x80) + bytes(payload)


def decode_dpg_response(data: bytes) -> bytes | None:
    """DPG notifications start with 0x01 on success; payload follows the 2-byte header."""
    if len(data) < 2 or data[0] != 0x01:
        return None
    return bytes(data[2:])


def decode_base_offset(payload: bytes) -> float | None:
    """Base offset payload: [flag, uint16 LE in 0.1 mm]."""
    if len(payload) < 3:
        return None
    return struct.unpack("<H", payload[1:3])[0] / 10
