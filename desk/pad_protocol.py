"""UREVO walking pad protocol (measured on SpaceWalk E4W, BLE name URTM026, firmware V90.08.12).

The pad also exposes standard FTMS (0x1826), but on this model FTMS treadmill data goes silent
while the belt runs, and after the vendor handshake below FTMS control commands are ignored.
So everything goes over the vendor service 0xFFF0:

- write FFF2, notify FFF1; frames are  02 <family> <payload...> <checksum> 03
- handshake: 02 51 0B 03, then 02 50 03 09 03 -> the pad acks and pushes a status frame every second
- status frames (family 0x51): byte 2 = state; running frames carry speed, time, distance, kcal, steps

Community references: jomifepe/urevo-darwin, TechHQUSA/underfoot, blak3r/treadspan.
"""

FTMS_SERVICE = "00001826-0000-1000-8000-00805f9b34fb"
CHR_SPEED_RANGE = "00002ad4-0000-1000-8000-00805f9b34fb"  # FTMS, still readable: 1.0-6.0 km/h, step 0.1
CHR_NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
CHR_WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"

DEFAULT_RANGE = (1.0, 6.0, 0.1)  # km/h: min, max, step

# Pad states (byte 2 of a 0x51 status frame)
IDLE, STOPPED, COUNTDOWN, RUNNING, STOPPING, STANDBY, PAUSED = 0x00, 0x01, 0x02, 0x03, 0x04, 0x06, 0x0A


def frame(*payload: int) -> bytes:
    """02 <payload> <checksum> 03, checksum = (sum of payload & 0xFF) ^ 0x5A."""
    return bytes([0x02, *payload, (sum(payload) & 0xFF) ^ 0x5A, 0x03])


HANDSHAKE = (frame(0x51), frame(0x50, 0x03))  # 02 51 0B 03, 02 50 03 09 03
START = (frame(0x53, 0x01, *[0x00] * 9), frame(0x40, 0x02))
STOP = frame(0x53, 0x03)


def set_speed(kmh: float) -> bytes:
    return frame(0x53, 0x02, *round(kmh * 10).to_bytes(2, "little"))  # 0.1 km/h


def parse_status(data: bytes) -> dict | None:
    """Decode a 0x51 status frame. Returns None for anything else (acks, other families, bad checksum).

    Short frames (idle, countdown) checksum the family byte too; the 19-byte data frames do not.
    """
    d = bytes(data)
    if len(d) < 5 or d[0] != 0x02 or d[1] != 0x51 or d[-1] != 0x03:
        return None
    covered = d[2:-2] if len(d) >= 19 else d[1:-2]
    if (sum(covered) & 0xFF) ^ 0x5A != d[-2]:
        return None
    out = {"state": d[2]}
    if d[2] == COUNTDOWN and len(d) >= 6:
        out["countdown"] = d[3]
    if len(d) >= 19:
        u16 = lambda i: int.from_bytes(d[i : i + 2], "little")
        out.update(
            speed=u16(3) / 10,  # km/h
            elapsed_s=u16(5),
            distance_m=u16(7) * 10,
            kcal=u16(9) / 10,
            steps=u16(11),
        )
    return out


def decode_speed_range(data: bytes) -> tuple[float, float, float]:
    if len(data) < 6:
        return DEFAULT_RANGE
    lo, hi, step = (int.from_bytes(data[i : i + 2], "little") / 100 for i in (0, 2, 4))
    return lo, hi, step or 0.1


def clamp_speed(kmh: float, lo: float, hi: float, step: float) -> float:
    kmh = min(hi, max(lo, kmh))
    return round(round(kmh / step) * step, 2)
