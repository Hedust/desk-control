"""Talks to the UREVO walking pad over BLE on a private asyncio thread.

Same model as DeskController: public methods are thread-safe and non-blocking, state changes
go out through `on_change(state_dict)` on the BLE thread.

The pad is driven through its vendor protocol (see pad_protocol.py). It reports its state and
live data every second, so the belt state shown here follows the pad itself, including starts
and stops made with the remote. A speed change is confirmed against the reported speed and
re-sent a few times if it does not take.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime, timedelta

from bleak import BleakClient, BleakScanner

from . import pad_protocol as pp
from . import settings as settings_store

log = logging.getLogger(__name__)

SCAN_WINDOW_S = 10
START_ATTEMPTS = 3  # from standby the first start only wakes the pad
START_RETRY_S = 3  # no countdown within this -> send the start again
STOP_ATTEMPTS = 3
STOP_RETRY_S = 1.5  # the pad reports its state every second
SPEED_RETRY_S = 3
SPEED_ATTEMPTS = 4
SPEED_DEBOUNCE_S = 0.4
SILENCE_S = 6  # no status frame for this long -> repeat the handshake
COUNTERS = ("elapsed_s", "distance_m", "steps", "kcal")


class PadController:
    def __init__(self, settings: dict, on_change):
        self.settings = settings
        self.on_change = on_change

        self.status = "idle"  # idle | no_device | searching | connecting | connected | error
        self.message = ""
        self.belt = "stopped"  # stopped | starting | countdown | running | stopping
        self.countdown = 0
        self.speed = 0.0  # reported by the pad
        self.target = float(settings["pad_speed"])
        self.range = pp.DEFAULT_RANGE
        self.session = {"elapsed_s": 0, "distance_m": 0, "steps": None, "kcal": None}
        self.scan_results: list[dict] | None = None
        self.scanning = False

        self._client: BleakClient | None = None
        self._speed_pending = False
        self._speed_attempts = 0
        self._speed_sent = 0.0
        self._speed_task: asyncio.Task | None = None
        self._last_frame = 0.0
        # Daily totals are built from increments of the pad's counters, which restart at 0 on every run.
        self._counters_lock = threading.Lock()
        self._base: dict | None = None  # last counters seen
        self._pending = dict.fromkeys(COUNTERS, 0)  # increments not yet taken by consume()
        self._walk: dict | None = None  # the current / last walk, for the daily list
        self._loop = asyncio.new_event_loop()
        self._wake = asyncio.Event()
        self._drop = asyncio.Event()
        threading.Thread(target=self._run, name="pad-ble", daemon=True).start()

    # ---- thread-safe public API ----------------------------------------------------

    def start(self) -> None:
        self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._start()))

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._stop()))

    def set_target(self, kmh: float) -> None:
        self._loop.call_soon_threadsafe(self._set_target, float(kmh))

    def change_speed(self, delta: float) -> None:
        self._loop.call_soon_threadsafe(lambda: self._set_target(self.target + float(delta)))

    def scan(self) -> None:
        self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._scan()))

    def select_device(self, address: str | None, name: str | None) -> None:
        self._loop.call_soon_threadsafe(self._select_device, address, name)

    def shutdown(self, timeout: float = 5) -> None:
        fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        try:
            fut.result(timeout)
        except Exception:
            pass

    def set_goal(self, steps: int) -> None:
        self.settings["pad_step_goal"] = max(0, int(steps))
        settings_store.save(self.settings)
        self._loop.call_soon_threadsafe(self._emit)

    def consume(self) -> tuple[dict, dict | None]:
        """Counter increments since the last call, plus a snapshot of the current/last run."""
        with self._counters_lock:
            delta, self._pending = self._pending, dict.fromkeys(COUNTERS, 0)
            run = {k: v for k, v in self._walk.items() if k not in ("speed_sum", "samples")} if self._walk else None
        return delta, run

    @property
    def walking_kmh(self) -> float | None:
        """Belt speed while the belt runs and we are connected, otherwise None."""
        if self.belt == "running" and self.status == "connected":
            return self.speed
        return None

    def state(self) -> dict:
        lo, hi, step = self.range
        return {
            "status": self.status,
            "message": self.message,
            "device": {"address": self.settings["pad_address"], "name": self.settings["pad_name"]},
            "belt": self.belt,
            "countdown": self.countdown,
            "speed": round(self.speed, 1),
            "target": round(self.target, 1),
            "range": {"min": lo, "max": hi, "step": step},
            "session": dict(self.session),
            "stepGoal": self.settings["pad_step_goal"],
            "scanning": self.scanning,
            "scanResults": self.scan_results,
        }

    # ---- loop thread ---------------------------------------------------------------

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.create_task(self._connection_loop())
        self._loop.create_task(self._watchdog())
        self._loop.run_forever()

    def _emit(self, **changes) -> None:
        for k, v in changes.items():
            setattr(self, k, v)
        try:
            self.on_change(self.state())
        except Exception:
            log.exception("on_change failed")

    async def _connection_loop(self) -> None:
        last_error = None
        while True:
            address = self.settings["pad_address"]
            if not address:
                self._emit(status="no_device", message="")
                await self._wake.wait()
                self._wake.clear()
                continue
            try:
                await self._session(address)
                last_error = None
            except Exception as e:
                if repr(e) != last_error:  # retried every 2 s: log a lasting failure (Bluetooth off) once
                    log.warning("pad connection failed: %r", e)
                last_error = repr(e)
                self._emit(status="error", message=pad_error(e))
            try:
                await asyncio.wait_for(self._wake.wait(), 2)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _session(self, address: str) -> None:
        self._drop.clear()
        self._emit(status="searching", message="")
        # The pad advertises only for a moment after power-on, so keep scanning until it shows up.
        device = None
        while device is None:
            if self._drop.is_set():
                return
            device = await BleakScanner.find_device_by_address(address, timeout=SCAN_WINDOW_S)

        self._emit(status="connecting", message="")
        lost = asyncio.Event()
        client = BleakClient(
            device, disconnected_callback=lambda _: self._loop.call_soon_threadsafe(lost.set), timeout=30
        )
        await client.connect()
        try:
            self._client = client
            try:
                self.range = pp.decode_speed_range(await client.read_gatt_char(pp.CHR_SPEED_RANGE))
            except Exception:
                pass
            self.target = pp.clamp_speed(self.target, *self.range)
            await client.start_notify(pp.CHR_NOTIFY, self._on_frame)
            await self._handshake()
            log.info("pad connected: %s", address)
            self._emit(status="connected", message="")

            waits = [asyncio.ensure_future(lost.wait()), asyncio.ensure_future(self._drop.wait())]
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            for w in waits:
                w.cancel()
        finally:
            self._client = None
            try:
                await client.disconnect()
            except Exception:
                pass
            # The belt state is unknown until we are back; a running belt keeps running without us.
            self._emit(status="idle", message="Megszakadt a kapcsolat, újra keresem…")

    async def _handshake(self) -> None:
        self._last_frame = time.monotonic()  # give the pad time to answer before the watchdog repeats it
        for fr in pp.HANDSHAKE:
            await self._write(fr)
            await asyncio.sleep(0.3)

    async def _write(self, data: bytes) -> bool:
        client = self._client
        if not client:
            return False
        try:
            await asyncio.wait_for(client.write_gatt_char(pp.CHR_WRITE, data, response=True), 5)
            return True
        except Exception as e:
            log.warning("pad write %s failed: %r", data.hex(" "), e)
            return False

    def _on_frame(self, _, data) -> None:
        st = pp.parse_status(bytes(data))
        if st is None:
            return  # command acks and other families
        self._last_frame = time.monotonic()
        state = st["state"]
        if "speed" in st:
            self.speed = st["speed"]
            self.session = {k: st[k] for k in COUNTERS}
            self._track_counters(state, st)

        if state == pp.COUNTDOWN:
            self.belt, self.countdown = "countdown", st.get("countdown", 0)
        elif state == pp.RUNNING:
            self.belt, self.countdown = "running", 0
            self._follow_speed()
        elif state == pp.STOPPING:
            self.belt = "stopping"
        elif self.belt == "starting":
            pass  # start sent, the countdown has not begun yet; _start() decides about retries
        else:
            self.belt, self.countdown = "stopped", 0
            if state not in (pp.STOPPED, pp.PAUSED):
                self.speed = 0.0
        self._emit()

    def _track_counters(self, state: int, st: dict) -> None:
        cur = {k: st[k] for k in COUNTERS}
        with self._counters_lock:
            # On the first frame after the app starts, the counters shown were already counted
            # (or are from a walk made without the app), so they only become the baseline.
            if self._base is not None:
                reset = cur["elapsed_s"] < self._base["elapsed_s"]  # the pad restarts its counters per run
                prev = dict.fromkeys(COUNTERS, 0) if reset else self._base
                for k in COUNTERS:
                    if cur[k] > prev[k]:
                        self._pending[k] += cur[k] - prev[k]
                if reset:
                    self._walk = None
            self._base = cur
            if self._walk is None and state == pp.RUNNING:
                # start = now - the pad's own clock, so the same walk gets the same start after an app restart
                start = datetime.now() - timedelta(seconds=cur["elapsed_s"])
                self._walk = {"start": start.isoformat(timespec="seconds"), "speed_sum": 0.0, "samples": 0}
            if self._walk:
                self._walk.update(cur)
                if state == pp.RUNNING and st["speed"] > 0:
                    self._walk["speed_sum"] += st["speed"]
                    self._walk["samples"] += 1
                n = self._walk["samples"]
                self._walk["avg_kmh"] = round(self._walk["speed_sum"] / n, 2) if n else 0.0

    def _follow_speed(self) -> None:
        """Bring the belt to the target; adopt the pad's speed when it was changed with the remote."""
        if not self._speed_pending:
            if self.speed > 0 and abs(self.speed - self.target) > 0.05:
                self.target = self.speed  # changed on the remote
            return
        if abs(self.speed - self.target) < 0.05:
            self._speed_pending = False
        elif time.monotonic() - self._speed_sent > SPEED_RETRY_S:
            if self._speed_attempts >= SPEED_ATTEMPTS:
                self._speed_pending = False
                self.message = "A sétapad nem vette át a sebességet."
                return
            self._speed_attempts += 1
            self._speed_sent = time.monotonic()
            self._loop.create_task(self._write(pp.set_speed(self.target)))

    # ---- run control ----

    async def _start(self) -> None:
        if self.status != "connected" or self.belt != "stopped":
            return
        self._speed_pending, self._speed_attempts, self._speed_sent = True, 0, 0.0
        self._emit(belt="starting", message="")
        # From standby the first start only wakes the pad, so repeat it until the countdown begins.
        for attempt in range(START_ATTEMPTS):
            for fr in pp.START:
                if not await self._write(fr):
                    self._emit(belt="stopped", message="Nem sikerült elküldeni az indítást.")
                    return
                await asyncio.sleep(0.3)
            deadline = time.monotonic() + START_RETRY_S
            while self.belt == "starting" and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            if self.belt != "starting":
                return  # countdown/running began, or Stop was pressed
            log.info("start not taken (attempt %d), repeating", attempt + 1)
        self._emit(belt="stopped", message="Nem indult el. Kapcsold ki-be a sétapadot, és próbáld újra.")

    async def _stop(self) -> None:
        self._speed_pending = False
        if self.belt == "starting":
            self.belt = "stopped"
        self._emit(message="")
        # Always sent, whatever we think the belt is doing, and repeated until the pad reports it took it.
        for _ in range(STOP_ATTEMPTS):
            sent = await self._write(pp.STOP)
            await asyncio.sleep(STOP_RETRY_S)
            if sent and self.belt not in ("running", "countdown"):
                return
        self._emit(message="Nem sikerült leállítani. Használd a távirányítót vagy a főkapcsolót.")

    def _set_target(self, kmh: float) -> None:
        self.target = pp.clamp_speed(kmh, *self.range)
        if self.target != self.settings["pad_speed"]:  # a held arrow key at the limit must not rewrite the file
            self.settings["pad_speed"] = self.target
            settings_store.save(self.settings)
        self._speed_pending, self._speed_attempts = True, 0
        self._emit(message="")
        if self.belt == "running":
            if self._speed_task and not self._speed_task.done():
                self._speed_task.cancel()
            self._speed_task = self._loop.create_task(self._debounced_speed())

    async def _debounced_speed(self) -> None:
        await asyncio.sleep(SPEED_DEBOUNCE_S)
        self._speed_attempts += 1
        self._speed_sent = time.monotonic()
        await self._write(pp.set_speed(self.target))

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(2)
            if self.status == "connected" and time.monotonic() - self._last_frame > SILENCE_S:
                log.info("no status from the pad, repeating handshake")
                await self._handshake()

    # ---- device selection ----

    def _select_device(self, address: str | None, name: str | None) -> None:
        self.settings["pad_address"] = address
        self.settings["pad_name"] = name
        settings_store.save(self.settings)
        self.scan_results = None
        self._drop.set()
        self._wake.set()
        self._emit()

    async def _scan(self) -> None:
        if self.scanning:
            return
        self._emit(scanning=True, scan_results=None)
        results = []
        try:
            found = await BleakScanner.discover(timeout=8, return_adv=True)
            for address, (dev, adv) in found.items():
                name = adv.local_name or dev.name or ""
                uuids = [u.lower() for u in adv.service_uuids]
                is_pad = pp.FTMS_SERVICE in uuids or name.upper().startswith("URTM")
                if is_pad or name:
                    results.append({"address": address, "name": name or address, "rssi": adv.rssi, "isPad": is_pad})
            results.sort(key=lambda r: (not r["isPad"], -r["rssi"]))
        except Exception as e:
            log.warning("pad scan failed: %r", e)
            self.message = pad_error(e)
        self._emit(scanning=False, scan_results=results[:15])

    async def _shutdown(self) -> None:
        if self.belt != "stopped":
            await self._stop()
        self._drop.set()
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:
                pass


def pad_error(e: Exception) -> str:
    low = str(e).lower()
    if "turned off" in low or "radio" in low:
        return "A Bluetooth ki van kapcsolva ezen a gépen."
    if isinstance(e, TimeoutError) or "timeout" in low or "unreachable" in low:
        return "A sétapad nem válaszol. Kapcsold ki-be, és kapcsold ki a telefon Bluetooth-ját."
    return f"Hiba: {e or type(e).__name__}"
