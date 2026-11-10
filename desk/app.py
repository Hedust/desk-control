"""Window (pywebview) + system tray (pystray) around the desk and walking pad controllers."""

import ctypes
import json
import logging
import shutil
import threading
import winreg
import time
from pathlib import Path
from xml.sax.saxutils import escape

import pystray
import webview
from PIL import Image

from . import autostart
from . import settings as settings_store
from .controller import DeskController
from .pad import PadController
from .settings import DATA_DIR
from .stats import StatsTracker, idle_seconds, posture_for

APP_NAME = "Desk Control"
APP_ID = "Hedsut.DeskControl"
UI_DIR = Path(__file__).resolve().parent / "ui"
STATS_TICK_S = 5
log = logging.getLogger(__name__)


class Api:
    """Methods exposed to JavaScript as window.pywebview.api.*"""

    def __init__(self, app: "DeskApp"):
        self._app = app

    def get_state(self):
        return self._app.full_state()

    # walking pad
    def pad_start(self):
        self._app.pad.start()

    def pad_stop(self):
        self._app.pad.stop()

    def pad_set_target(self, kmh):
        self._app.pad.set_target(kmh)

    def pad_change_speed(self, delta):
        self._app.pad.change_speed(delta)

    def pad_scan(self):
        self._app.pad.scan()

    def pad_select_device(self, address, name):
        self._app.pad.select_device(address, name)

    def pad_set_goal(self, steps):
        self._app.pad.set_goal(steps)

    # desk

    def nudge(self, direction):
        self._app.desk.nudge(direction)

    def stop(self):
        self._app.desk.stop()

    def go_preset(self, name):
        self._app.desk.go_preset(name)

    def save_preset(self, name):
        self._app.desk.save_preset(name)

    def scan(self):
        self._app.desk.scan()

    def select_device(self, address, name):
        self._app.desk.select_device(address, name)

    def get_autostart(self):
        return autostart.is_enabled()

    def set_autostart(self, enabled):
        try:
            return autostart.set_enabled(bool(enabled))
        except OSError:
            log.exception("autostart")
            return autostart.is_enabled()

    def minimize(self):
        self._app.window.minimize()

    def hide(self):
        self._app.hide()


class DeskApp:
    def __init__(self, start_hidden: bool):
        self.start_hidden = start_hidden
        self.quitting = False
        self._state_changed = threading.Event()
        self._tray_title = None
        self._tray_menu_key = None
        self.settings = settings_store.load()
        self.stats = StatsTracker()
        self._stats_lock = threading.Lock()

        self.window = webview.create_window(
            APP_NAME,
            url=str(UI_DIR / "index.html"),
            js_api=Api(self),
            width=380,
            height=690,
            resizable=False,
            frameless=True,
            easy_drag=False,
            background_color="#07080a",
            hidden=start_hidden,
        )
        self.window.events.closing += self._on_closing
        self.desk = DeskController(self.settings, on_change=self._on_state)
        self.pad = PadController(self.settings, on_change=self._on_state)
        self.tray = pystray.Icon("LinakDesk", tray_image(), APP_NAME, menu=self._tray_menu())

    def run(self) -> None:
        threading.Thread(target=self._push_loop, name="ui-push", daemon=True).start()
        threading.Thread(target=self._stats_loop, name="stats", daemon=True).start()
        self.tray.run_detached()
        # Own taskbar identity, so Windows shows our icon instead of grouping under python.exe.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        register_app_id()
        self.window.events.shown += lambda: set_window_icon(APP_NAME)
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(DATA_DIR / "webview"))

    # ---- window ----

    def show(self) -> None:
        self.window.show()
        self.window.restore()

    def hide(self) -> None:
        self.window.hide()

    def _on_closing(self):
        if self.quitting:
            return True
        self.hide()  # Alt+F4 / close -> keep running in the tray
        return False

    def quit(self) -> None:
        self.quitting = True
        self.pad.shutdown()  # stops a running belt
        self.desk.shutdown()
        delta, run = self.pad.consume()
        with self._stats_lock:
            self.stats.add_walk(delta)
            if run and run["elapsed_s"] > 0:
                self.stats.upsert_run(run)
            self.stats.save()
        self.tray.stop()
        self.window.destroy()

    # ---- stats ----

    def _stats_loop(self) -> None:
        while True:
            try:
                self._stats_tick()
            except Exception:  # e.g. a transient PermissionError while saving must not end the thread
                log.exception("stats tick failed")
            time.sleep(STATS_TICK_S)

    def _stats_tick(self) -> None:
        if self.pad.walking_kmh is not None:
            posture, active = "walk", True  # blocks sit/stand; walking itself comes from the pad's counters
        else:
            cm = self.desk.height_cm
            posture = posture_for(cm, self.settings["stand_threshold_cm"]) if cm is not None else None
            active = idle_seconds() < self.settings["idle_minutes"] * 60
        delta, run = self.pad.consume()
        with self._stats_lock:
            self.stats.tick(time.monotonic(), posture, active)
            if any(delta.values()):
                self.stats.add_walk(delta)
                self._check_step_goal()
            if run and run["elapsed_s"] > 0:
                self.stats.upsert_run(run)
            self.stats.save_if_due()
        self._state_changed.set()
        self._ensure_tray_icon()

    def _ensure_tray_icon(self) -> None:
        """Windows sometimes drops the tray icon (e.g. after sleep or a display change) without telling us."""
        from pystray._util import win32  # pystray 0.19 internals: its window and icon id

        hwnd = getattr(self.tray, "_hwnd", None)
        if not hwnd or not self.tray.visible:
            return
        nid = win32.NOTIFYICONDATAW(cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW), hWnd=hwnd, hID=id(self.tray), uFlags=0)
        if not win32.Shell_NotifyIcon(win32.NIM_MODIFY, ctypes.byref(nid)):
            log.info("tray icon missing, adding it again")
            ctypes.windll.user32.PostMessageW(hwnd, win32.WM_TASKBARCREATED, 0, 0)  # pystray re-adds it on its own thread

    def _check_step_goal(self) -> None:
        """Windows notification once a day when today's steps reach the goal (again if the goal is raised)."""
        goal = self.settings["pad_step_goal"]
        today = self.stats.summary(1)[0]
        mark = [today["date"], goal]
        if goal <= 0 or today["steps"] < goal or self.settings.get("pad_goal_notified") == mark:
            return
        self.settings["pad_goal_notified"] = mark
        settings_store.save(self.settings)
        steps = f"{today['steps']:,}".replace(",", " ")
        log.info("step goal %d reached (%d steps)", goal, today["steps"])
        self.notify("Lépéscél teljesítve", f"Ma már {steps} lépést tettél meg. Szép munka!")

    def notify(self, title: str, message: str) -> None:
        """Real toast: kept in the notification centre if Do Not Disturb hides the banner (tray balloons vanish)."""
        try:
            show_toast(title, message)
        except Exception:
            log.exception("toast failed, falling back to a tray balloon")
            try:
                self.tray.notify(message, title)
            except Exception:
                log.exception("tray notification failed")

    # ---- state push (keeps the BLE threads from blocking on the webview) ----

    def full_state(self) -> dict:
        with self._stats_lock:
            stats, runs = self.stats.summary(7), self.stats.runs()
        return {"desk": self.desk.state(), "pad": self.pad.state(), "stats": stats, "runs": runs}

    def _on_state(self, _state: dict) -> None:
        self._state_changed.set()

    def _push_loop(self) -> None:
        while True:
            self._state_changed.wait()
            self._state_changed.clear()
            try:
                state = self.full_state()
                try:
                    self.window.evaluate_js(f"window.deskUpdate && window.deskUpdate({json.dumps(state)})")
                except Exception:
                    log.debug("push failed", exc_info=True)
                self._update_tray(state)
            except Exception:
                log.exception("state push failed")
            time.sleep(0.05)  # coalesce bursts of height notifications

    def _update_tray(self, state: dict) -> None:
        desk, pad = state["desk"], state["pad"]
        if desk["height"] is not None:
            label = "Álló" if desk["posture"] == "stand" else "Ülő"
            title = f"{desk['height']:.1f} cm ({label})"
        else:
            title = f"{APP_NAME}: asztal nincs csatlakozva"
        if pad["belt"] == "running":
            steps = f"{int(state['stats'][-1]['steps']):,}".replace(",", " ")  # today's total, as on the goal bar
            title += f" · {pad['speed']:.1f} km/h · {steps}"
            if pad["stepGoal"]:
                title += f" / {pad['stepGoal']:,}".replace(",", " ")
        if title != self._tray_title:
            self._tray_title = title
            self.tray.title = title
        # The menu's enabled flags and labels are only re-read on update_menu(). It destroys the old menu,
        # even an open one, so it must not follow the title (which changes every second while walking).
        key = (desk["status"], pad["status"], pad["belt"], pad["target"], tuple(desk["presets"].values()))
        if key != self._tray_menu_key:
            self._tray_menu_key = key
            self.tray.update_menu()

    # ---- tray ----

    def _tray_menu(self) -> pystray.Menu:
        presets = lambda: self.settings["presets"]
        desk_ok = lambda _item: self.desk.status == "connected"
        pad_can_start = lambda _item: self.pad.status == "connected" and self.pad.belt == "stopped"
        pad_ok = lambda _item: self.pad.status == "connected"
        return pystray.Menu(
            pystray.MenuItem("Megnyitás", lambda: self.show(), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: f"Ülő  ({presets()['sit']:.1f} cm)", lambda: self.desk.go_preset("sit"), enabled=desk_ok),
            pystray.MenuItem(lambda _i: f"Álló  ({presets()['stand']:.1f} cm)", lambda: self.desk.go_preset("stand"), enabled=desk_ok),
            pystray.MenuItem("Asztal megállítása", lambda: self.desk.stop(), enabled=desk_ok),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: f"Sétapad indítása  ({self.pad.target:.1f} km/h)", lambda: self.pad.start(), enabled=pad_can_start),
            pystray.MenuItem("Sétapad leállítása", lambda: self.pad.stop(), enabled=pad_ok),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Kilépés", lambda: self.quit()),
        )


ICON_ICO = UI_DIR / "icon.ico"  # generated by tools/make_icon.py


def tray_image() -> Image.Image:
    return Image.open(UI_DIR / "icon.png")


def register_app_id() -> None:
    """Name and icon Windows shows on our notifications (otherwise it shows the raw app ID)."""
    try:
        icon = DATA_DIR / "icon.png"  # the exe's own copy lives in a temp dir that is gone after exit
        shutil.copyfile(UI_DIR / "icon.png", icon)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))
    except OSError:
        log.exception("could not register the app ID")


def show_toast(title: str, message: str) -> None:
    from winrt.windows.data.xml.dom import XmlDocument
    from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager

    doc = XmlDocument()
    doc.load_xml(
        f'<toast><visual><binding template="ToastGeneric"><text>{escape(title)}</text>'
        f"<text>{escape(message)}</text></binding></visual></toast>"
    )
    ToastNotificationManager.create_toast_notifier_with_id(APP_ID).show(ToastNotification(doc))


def set_window_icon(title: str) -> None:
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return
    LR_LOADFROMFILE, IMAGE_ICON, WM_SETICON = 0x10, 1, 0x80
    for which, size in ((1, 256), (0, 32)):  # ICON_BIG, ICON_SMALL
        hicon = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if hicon:
            user32.SendMessageW(hwnd, WM_SETICON, which, hicon)


def already_running() -> bool:
    # use_last_error: a separate GetLastError() call can already see another API's error code
    ctypes.WinDLL("kernel32", use_last_error=True).CreateMutexW(None, False, "Local\\LinakDeskApp")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
