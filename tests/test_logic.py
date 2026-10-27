from datetime import date

from desk import protocol as p
from desk.stats import StatsTracker


def test_height_roundtrip():
    raw, speed = p.decode_height_speed(bytes([0x10, 0x27, 0xF4, 0x01]))  # 10000, 500
    assert (raw, speed) == (10000, 500)
    assert p.raw_to_mm(raw, 620) == 1620
    assert p.encode_target(p.mm_to_raw(1100, 620)) == (4800).to_bytes(2, "little")


def test_dpg_frames():
    assert p.dpg_read(p.DPG_USER_ID) == bytes([0x7F, 0x86, 0x00])
    assert p.dpg_write(p.DPG_USER_ID, b"\x01\x02") == bytes([0x7F, 0x86, 0x80, 0x01, 0x02])
    assert p.decode_dpg_response(bytes([0x01, 0x03, 0x01, 0x3C, 0x18])) == bytes([0x01, 0x3C, 0x18])
    assert p.decode_dpg_response(bytes([0x02, 0x00])) is None
    assert p.decode_base_offset(bytes([0x01, 0x38, 0x18])) == 620.0  # 0x1838 = 6200 * 0.1 mm


def test_stats_only_counts_active_connected_short_gaps(tmp_path):
    t = StatsTracker(tmp_path / "s.json")
    d = date.today()
    t.tick(0, "sit", True, d)  # first tick only sets the baseline
    t.tick(5, "sit", True, d)
    t.tick(10, "stand", True, d)
    t.tick(15, "stand", False, d)  # idle -> skipped
    t.tick(20, None, True, d)  # disconnected -> skipped
    t.tick(500, "stand", True, d)  # gap after sleep -> skipped
    t.tick(505, "stand", True, d)
    assert t.days[d.isoformat()] == {"sit": 5, "stand": 10}

    t.save()
    reloaded = StatsTracker(tmp_path / "s.json")
    assert reloaded.summary(2, today=d)[-1] == {"date": d.isoformat(), "sit": 5, "stand": 10}
