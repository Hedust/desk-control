from datetime import date, timedelta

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
    assert reloaded.summary(2, today=d)[-1] == {"date": d.isoformat(), "sit": 5, "stand": 10, "walk": 0, "walk_m": 0, "steps": 0, "kcal": 0}


def test_walk_totals_and_runs(tmp_path):
    t = StatsTracker(tmp_path / "s.json")
    d = date.today()
    t.tick(0, "walk", True, d)
    t.tick(10, "walk", True, d)  # walking blocks sit/stand; its time comes from the pad's counters
    t.add_walk({"elapsed_s": 60, "distance_m": 40, "steps": 80, "kcal": 2.5}, d)
    t.add_walk({"elapsed_s": 30, "distance_m": 20, "steps": 41, "kcal": 1.0}, d)
    day = t.summary(1, today=d)[0]
    assert (day["sit"], day["walk"], day["walk_m"], day["steps"], day["kcal"]) == (0, 90, 60, 121, 4)

    # The same walk seen again after an app restart (start differs by a second) updates, not duplicates.
    t.upsert_run({"start": f"{d}T09:00:00", "elapsed_s": 60, "steps": 80})
    t.upsert_run({"start": f"{d}T09:00:01", "elapsed_s": 90, "steps": 121})
    t.upsert_run({"start": f"{d}T11:30:00", "elapsed_s": 10, "steps": 9})
    assert [(r["start"][11:], r["steps"]) for r in t.runs(d)] == [("09:00:00", 121), ("11:30:00", 9)]

    # Seen on the real pad: after a restart mid-walk the start had drifted by 12 s. Still the same walk.
    t.upsert_run({"start": f"{d}T12:30:36", "elapsed_s": 4188, "steps": 5175})
    t.upsert_run({"start": f"{d}T12:30:24", "elapsed_s": 8157, "steps": 10186})
    # A new short walk right at the end of a long one is a walk of its own.
    t.upsert_run({"start": f"{d}T14:46:30", "elapsed_s": 5, "steps": 6})
    assert [(r["start"][11:], r["steps"]) for r in t.runs(d)][2:] == [("12:30:36", 10186), ("14:46:30", 6)]

    # The pad keeps reporting yesterday's last walk after midnight: it stays on its own day.
    yesterday = d - timedelta(days=1)
    t.upsert_run({"start": f"{yesterday}T19:00:00", "elapsed_s": 600, "steps": 700})
    assert len(t.runs(d)) == 4 and [r["steps"] for r in t.runs(yesterday)] == [700]


def test_pad_vendor_protocol():
    from desk import pad_protocol as pp

    # Commands the URTM026 accepted on the real pad.
    assert pp.HANDSHAKE == (bytes.fromhex("02510b03"), bytes.fromhex("0250030903"))
    assert pp.START == (bytes.fromhex("0253010000000000000000000e03"), bytes.fromhex("0240021803"))
    assert pp.STOP == bytes.fromhex("0253030c03")
    assert pp.set_speed(2.0) == bytes.fromhex("02530214003303")

    # Frames captured from the pad: idle, countdown, running, paused after a stop.
    assert pp.parse_status(bytes.fromhex("0251000b03")) == {"state": pp.IDLE}
    assert pp.parse_status(bytes.fromhex("025102030c03")) == {"state": pp.COUNTDOWN, "countdown": 3}
    running = pp.parse_status(bytes.fromhex("0251031400280001000d002a00000000002d03"))
    assert running == {"state": pp.RUNNING, "speed": 2.0, "elapsed_s": 40, "distance_m": 10, "kcal": 1.3, "steps": 42}
    paused = pp.parse_status(bytes.fromhex("02510a0000500003001c006200000000008103"))
    assert paused["state"] == pp.PAUSED and paused["steps"] == 98 and paused["distance_m"] == 30
    assert pp.parse_status(bytes.fromhex("0251031400280001000d002a00000000002e03")) is None  # bad checksum
    assert pp.parse_status(bytes.fromhex("0250030000183103")) is None  # handshake ack, not a status

    assert pp.decode_speed_range(bytes.fromhex("6400580 20a00".replace(" ", ""))) == (1.0, 6.0, 0.1)
    assert pp.clamp_speed(6.7, 1.0, 6.0, 0.1) == 6.0


def test_pad_counts_increments_across_runs():
    from desk import pad_protocol as pp
    from desk.pad import PadController
    from desk.settings import DEFAULTS

    pad = PadController(dict(DEFAULTS), on_change=lambda s: None)
    import time

    time.sleep(0.3)
    assert pad._loop.is_running()  # regression: a field once shadowed the thread target and nothing ran

    def data_frame(state, speed, elapsed, dist10, kcal10, steps):
        body = [state, *(round(speed * 10)).to_bytes(2, "little"), *elapsed.to_bytes(2, "little"),
                *dist10.to_bytes(2, "little"), *kcal10.to_bytes(2, "little"), *steps.to_bytes(2, "little"), 0, 0, 0, 0]
        return bytes([0x02, 0x51, *body, (sum(body) & 0xFF) ^ 0x5A, 0x03])

    pad._on_frame(None, data_frame(pp.PAUSED, 0, 80, 3, 28, 98))  # old walk shown at connect: baseline only
    pad._on_frame(None, data_frame(pp.RUNNING, 1.0, 1, 0, 0, 1))  # new run: counters restarted
    pad._on_frame(None, data_frame(pp.RUNNING, 2.0, 61, 2, 20, 70))
    delta, run = pad.consume()
    assert delta == {"elapsed_s": 61, "distance_m": 20, "steps": 70, "kcal": 2.0}
    assert (run["elapsed_s"], run["steps"], run["avg_kmh"]) == (61, 70, 1.5)

    pad._on_frame(None, data_frame(pp.PAUSED, 0, 61, 2, 20, 70))  # stopped: nothing new
    assert pad.consume()[0] == {"elapsed_s": 0, "distance_m": 0, "steps": 0, "kcal": 0}
    assert pad.belt == "stopped"


def test_pad_start_retries_when_first_start_only_wakes_it():
    import asyncio
    from desk import pad_protocol as pp
    from desk import pad as pad_mod
    from desk.pad import PadController
    from desk.settings import DEFAULTS

    pad_mod.START_RETRY_S = 0.3  # keep the test fast
    pad = PadController(dict(DEFAULTS), on_change=lambda s: None)
    pad.status = "connected"
    starts = []

    async def fake_write(data):
        if data == pp.START[0]:
            starts.append(data)
            # 1st start: the pad only wakes from standby (idle). 2nd start: countdown begins.
            frame = pp.frame(0x51, pp.IDLE) if len(starts) == 1 else bytes.fromhex("025102030c03")
            pad._loop.call_later(0.05, pad._on_frame, None, frame)
        return True

    pad._write = fake_write
    asyncio.run_coroutine_threadsafe(pad._start(), pad._loop).result(5)
    assert len(starts) == 2 and pad.belt == "countdown"


def test_pad_stop_is_repeated_until_the_pad_takes_it():
    import asyncio
    from desk import pad as pad_mod
    from desk.pad import PadController
    from desk.settings import DEFAULTS

    pad_mod.STOP_RETRY_S = 0.05  # keep the test fast
    pad = PadController(dict(DEFAULTS), on_change=lambda s: None)
    pad.status, pad.belt = "connected", "running"
    stops = []

    async def fake_write(data):
        stops.append(data)
        if len(stops) == 1:
            return False  # the first write is lost
        pad.belt = "stopping"
        return True

    pad._write = fake_write
    asyncio.run_coroutine_threadsafe(pad._stop(), pad._loop).result(5)
    assert len(stops) == 2 and pad.message == ""

    pad.belt, pad._write = "running", lambda data: asyncio.sleep(0, False)  # no write ever arrives
    asyncio.run_coroutine_threadsafe(pad._stop(), pad._loop).result(5)
    assert pad.message.startswith("Nem sikerült leállítani")
