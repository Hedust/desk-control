"""Talks to the desk over BLE on a private asyncio thread.

Every public method is thread-safe and non-blocking, so the UI and tray threads can call
them directly. State changes are reported through the `on_change(state_dict)` callback,
which runs on the BLE thread and must not block.
"""

import asyncio
import logging
import threading
import time

from bleak import BleakClient, BleakScanner

from . import protocol as p
from . import settings as settings_store
from .stats import StatsTracker, idle_seconds, posture_for

log = logging.getLogger(__name__)

FALLBACK_BASE_MM = 620.0  # typical LINAK lowest position, used only if the desk doesn't report it
HOLD_REPEAT_S = 0.3  # how often a held up/down command is repeated
HOLD_GRACE_S = 0.7  # UI must re-send nudge() within this window, otherwise the desk stops
MOVE_PERIOD_S = 0.4
MOVE_TIMEOUT_S = 60
STATS_TICK_S = 5


class DeskError(Exception):
    pass


class DeskController:
    def __init__(self, on_change):
        self.on_change = on_change
        self.settings = settings_store.load()
        self.stats = StatsTracker()

        self.status = "idle"  # idle | no_device | connecting | connected | error
        self.message = ""
        self.raw: int | None = None
        self.speed = 0
        self.base_mm: float | None = None
        self.scan_results: list[dict] | None = None
        self.scanning = False

        self._client: BleakClient | None = None
        self._motion: asyncio.Task | None = None
        self._hold_dir: str | None = None
        self._hold_until = 0.0
        self._loop = asyncio.new_event_loop()
        self._wake = asyncio.Event()
        self._drop = asyncio.Event()  # set to force a disconnect (device changed / quitting)
        threading.Thread(target=self._run, name="desk-ble", daemon=True).start()

    # ---- thread-safe public API ----------------------------------------------------

    def nudge(self, direction: str) -> None:
        """Move up/down while called repeatedly (hold-to-move). Stops HOLD_GRACE_S after the last call."""
        if direction in ("up", "down"):
            self._loop.call_soon_threadsafe(self._nudge, direction)

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(self._start_motion, None)

    def go_to_cm(self, cm: float) -> None:
        self._loop.call_soon_threadsafe(self._go_to_cm, float(cm))

    def go_preset(self, name: str) -> None:
        cm = self.settings["presets"].get(name)
        if cm is not None:
            self.go_to_cm(cm)

    def save_preset(self, name: str) -> None:
        self._loop.call_soon_threadsafe(self._save_preset, name)

    def update_settings(self, changes: dict) -> None:
        self._loop.call_soon_threadsafe(self._update_settings, changes)

    def scan(self) -> None:
        self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._scan()))

    def select_device(self, address: str, name: str) -> None:
        self._loop.call_soon_threadsafe(self._select_device, address, name)

    def forget_device(self) -> None:
        self._loop.call_soon_threadsafe(self._select_device, None, None)

    def shutdown(self, timeout: float = 5) -> None:
        fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        try:
            fut.result(timeout)
        except Exception:
            pass

    def state(self) -> dict:
        cm = self.height_cm
        return {
            "status": self.status,
            "message": self.message,
            "device": {"address": self.settings["device_address"], "name": self.settings["device_name"]},
            "height": None if cm is None else round(cm, 1),
            "moving": self.speed != 0 or (self._motion is not None and not self._motion.done()),
            "posture": posture_for(cm, self.settings["stand_threshold_cm"]) if cm is not None else None,
            "presets": self.settings["presets"],
            "standThreshold": self.settings["stand_threshold_cm"],
            "stats": self.stats.summary(7),
            "scanning": self.scanning,
            "scanResults": self.scan_results,
        }

    @property
    def height_cm(self) -> float | None:
        if self.raw is None or self.base_mm is None or self.status != "connected":
            return None
        return p.raw_to_mm(self.raw, self.base_mm) / 10

    # ---- loop thread ---------------------------------------------------------------

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.create_task(self._connection_loop())
        self._loop.create_task(self._stats_loop())
        self._loop.run_forever()

    def _emit(self, **changes) -> None:
        for k, v in changes.items():
            setattr(self, k, v)
        try:
            self.on_change(self.state())
        except Exception:
            log.exception("on_change failed")

    async def _connection_loop(self) -> None:
        backoff = 2
        while True:
            address = self.settings["device_address"]
            if not address:
                self._emit(status="no_device", message="")
                await self._wake.wait()
                self._wake.clear()
                continue
            try:
                await self._session(address)
                backoff = 2
            except Exception as e:  # BleakError, DeskError, timeouts...
                log.warning("connection failed: %r", e)
                self._emit(status="error", message=friendly_error(e))
                backoff = min(backoff * 2, 30)
            # Wait before reconnecting, unless the device was changed in the meantime.
            try:
                await asyncio.wait_for(self._wake.wait(), backoff)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _session(self, address: str) -> None:
        self._drop.clear()
        self._emit(status="connecting", message="Kapcsolódás…")
        device = await BleakScanner.find_device_by_address(address, timeout=10)
        if device is None:
            raise DeskError("not_found")

        lost = asyncio.Event()
        # LINAK only talks to bonded hosts; pair=True bonds on first connect and is a no-op afterwards.
        client = BleakClient(
            device,
            disconnected_callback=lambda _: self._loop.call_soon_threadsafe(lost.set),
            timeout=20,
            pair=True,
        )
        await client.connect()
        try:
            self._client = client
            await self._init_desk(client)
            await client.start_notify(p.CHR_HEIGHT, self._on_height)
            raw, speed = p.decode_height_speed(await client.read_gatt_char(p.CHR_HEIGHT))
            self._emit(status="connected", message="", raw=raw, speed=speed)

            waits = [asyncio.ensure_future(lost.wait()), asyncio.ensure_future(self._drop.wait())]
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            for w in waits:
                w.cancel()
        finally:
            self._client = None
            if self._motion:
                self._motion.cancel()
            try:
                await client.disconnect()
            except Exception:
                pass
            self._emit(status="idle", message="Kapcsolat megszakadt", raw=None, speed=0)

    async def _init_desk(self, client: BleakClient) -> None:
        # DPG panels ignore remote commands until the stored user id starts with 0x01.
        try:
            user_id = await self._dpg(client, p.DPG_USER_ID)
            if user_id and user_id[0] != 1:
                await self._dpg(client, p.DPG_USER_ID, bytes([1]) + user_id[1:])
        except Exception as e:
            log.info("DPG user id not available: %r", e)

        base = self.settings["base_height_mm"]
        if base is None:
            try:
                payload = await self._dpg(client, p.DPG_BASE_OFFSET)
                base = p.decode_base_offset(payload) if payload else None
            except Exception as e:
                log.info("DPG base offset not available: %r", e)
        self.base_mm = float(base) if base else FALLBACK_BASE_MM

    async def _dpg(self, client: BleakClient, cmd: int, payload: bytes | None = None) -> bytes | None:
        reply: asyncio.Future = self._loop.create_future()

        def on_reply(_, data):
            if not reply.done():
                reply.set_result(bytes(data))

        await client.start_notify(p.CHR_DPG, on_reply)
        try:
            msg = p.dpg_write(cmd, payload) if payload is not None else p.dpg_read(cmd)
            await client.write_gatt_char(p.CHR_DPG, msg)
            return p.decode_dpg_response(await asyncio.wait_for(reply, 3))
        finally:
            await client.stop_notify(p.CHR_DPG)

    def _on_height(self, _, data) -> None:
        raw, speed = p.decode_height_speed(data)
        self._emit(raw=raw, speed=speed)

    async def _write(self, char: str, data: bytes) -> None:
        if not self._client:
            raise DeskError("not_connected")
        await self._client.write_gatt_char(char, data)

    # ---- motion ----

    def _start_motion(self, coro) -> None:
        if self._motion and not self._motion.done():
            self._motion.cancel()
        self._hold_dir = None
        if coro is None:  # plain stop
            self._motion = self._loop.create_task(self._send_stop())
        else:
            self._motion = self._loop.create_task(coro)
        self._emit()

    def _nudge(self, direction: str) -> None:
        self._hold_until = time.monotonic() + HOLD_GRACE_S
        if self._hold_dir == direction and self._motion and not self._motion.done():
            return
        self._start_motion(self._hold(direction))
        self._hold_dir = direction

    async def _hold(self, direction: str) -> None:
        cmd = p.CMD_UP if direction == "up" else p.CMD_DOWN
        try:
            await self._write(p.CHR_COMMAND, p.command(p.CMD_WAKEUP))
            while time.monotonic() < self._hold_until:
                await self._write(p.CHR_COMMAND, p.command(cmd))
                await asyncio.sleep(HOLD_REPEAT_S)
        finally:
            await self._send_stop()

    def _go_to_cm(self, cm: float) -> None:
        if self.base_mm is None or self.status != "connected":
            return
        self._start_motion(self._move_to(p.mm_to_raw(cm * 10, self.base_mm)))

    async def _move_to(self, target: int) -> None:
        if target < 0:
            target = 0
        try:
            await self._write(p.CHR_COMMAND, p.command(p.CMD_WAKEUP))
            await self._write(p.CHR_COMMAND, p.command(p.CMD_STOP))
            started_at, moved = time.monotonic(), False
            while time.monotonic() - started_at < MOVE_TIMEOUT_S:
                await self._write(p.CHR_TARGET, p.encode_target(target))
                await asyncio.sleep(MOVE_PERIOD_S)
                raw, speed = p.decode_height_speed(await self._client.read_gatt_char(p.CHR_HEIGHT))
                self._emit(raw=raw, speed=speed)
                if speed != 0:
                    moved = True
                elif moved or abs(raw - target) <= 20 or time.monotonic() - started_at > 3:
                    break  # arrived, hit a limit / obstacle, or never started
        finally:
            await self._send_stop()

    async def _send_stop(self) -> None:
        try:
            await self._write(p.CHR_COMMAND, p.command(p.CMD_STOP))
        except Exception:
            pass

    # ---- settings / device selection ----

    def _save_preset(self, name: str) -> None:
        cm = self.height_cm
        if cm is None:
            return
        self.settings["presets"][name] = round(cm, 1)
        settings_store.save(self.settings)
        self._emit()

    def _update_settings(self, changes: dict) -> None:
        allowed = {"stand_threshold_cm", "presets"}
        for k, v in changes.items():
            if k in allowed:
                self.settings[k] = v
        settings_store.save(self.settings)
        self._emit()

    def _select_device(self, address: str | None, name: str | None) -> None:
        self.settings["device_address"] = address
        self.settings["device_name"] = name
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
            found = await BleakScanner.discover(timeout=6, return_adv=True)
            for address, (dev, adv) in found.items():
                name = adv.local_name or dev.name or ""
                uuids = [u.lower() for u in adv.service_uuids]
                is_desk = p.SVC_CONTROL in uuids or any(w in name.lower() for w in ("desk", "linak"))
                if is_desk or name:
                    results.append({"address": address, "name": name or address, "rssi": adv.rssi, "isDesk": is_desk})
            results.sort(key=lambda r: (not r["isDesk"], -r["rssi"]))
        except Exception as e:
            log.warning("scan failed: %r", e)
            self.message = friendly_error(e)
        self._emit(scanning=False, scan_results=results[:15])

    # ---- stats ----

    async def _stats_loop(self) -> None:
        while True:
            cm = self.height_cm
            posture = posture_for(cm, self.settings["stand_threshold_cm"]) if cm is not None else None
            active = idle_seconds() < self.settings["idle_minutes"] * 60
            self.stats.tick(time.monotonic(), posture, active)
            self.stats.save_if_due()
            self._emit()
            await asyncio.sleep(STATS_TICK_S)

    async def _shutdown(self) -> None:
        self.stats.save()
        if self._motion and not self._motion.done():
            self._motion.cancel()
            await self._send_stop()
        self._drop.set()
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:
                pass


def friendly_error(e: Exception) -> str:
    text = str(e)
    low = text.lower()
    if text == "not_found":
        return "Nem találom az asztalt. Ébreszd fel (nyomj meg egy gombot a panelen), és zárd be a telefonos appot."
    if "turned off" in low or "radio" in low:
        return "A Bluetooth ki van kapcsolva ezen a gépen."
    if any(w in low for w in ("unreachable", "pair", "timeout", "denied", "protection")) or isinstance(e, TimeoutError):
        return "Az asztal nem fogadja a kapcsolatot. Tartsd nyomva a panel Bluetooth-gombját, amíg villogni kezd — az app magától újrapróbálja és párosít."
    return f"Hiba: {text or type(e).__name__}"
