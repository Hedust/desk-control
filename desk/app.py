"""Window (pywebview) + system tray (pystray) around the DeskController."""

import ctypes
import json
import logging
import threading
import time
from pathlib import Path

import pystray
import webview
from PIL import Image

from . import autostart
from .controller import DeskController
from .settings import DATA_DIR

APP_NAME = "Desk Control"
UI_DIR = Path(__file__).resolve().parent / "ui"
log = logging.getLogger(__name__)


class Api:
    """Methods exposed to JavaScript as window.pywebview.api.*"""

    def __init__(self, app: "DeskApp"):
        self._app = app

    def get_state(self):
        return self._app.desk.state()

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
        self._latest_state = None
        self._state_changed = threading.Event()
        self._tray_title = ""

        self.window = webview.create_window(
            APP_NAME,
            url=str(UI_DIR / "index.html"),
            js_api=Api(self),
            width=380,
            height=640,
            resizable=False,
            frameless=True,
            easy_drag=False,
            background_color="#07080a",
            hidden=start_hidden,
        )
        self.window.events.closing += self._on_closing
        self.desk = DeskController(on_change=self._on_state)
        self.tray = pystray.Icon("LinakDesk", tray_image(), APP_NAME, menu=self._tray_menu())

    def run(self) -> None:
        threading.Thread(target=self._push_loop, name="ui-push", daemon=True).start()
        self.tray.run_detached()
        # Own taskbar identity, so Windows shows our icon instead of grouping under python.exe.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hedsut.DeskControl")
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
        self.desk.shutdown()
        self.tray.stop()
        self.window.destroy()

    # ---- state push (keeps the BLE thread from blocking on the webview) ----

    def _on_state(self, state: dict) -> None:
        self._latest_state = state
        self._state_changed.set()

    def _push_loop(self) -> None:
        while True:
            self._state_changed.wait()
            self._state_changed.clear()
            state = self._latest_state
            try:
                self.window.evaluate_js(f"window.deskUpdate && window.deskUpdate({json.dumps(state)})")
            except Exception:
                log.debug("push failed", exc_info=True)
            self._update_tray(state)
            time.sleep(0.05)  # coalesce bursts of height notifications

    def _update_tray(self, state: dict) -> None:
        if state["height"] is not None:
            label = "Álló" if state["posture"] == "stand" else "Ülő"
            title = f"{APP_NAME}: {state['height']:.1f} cm ({label})"
        else:
            title = f"{APP_NAME}: nincs kapcsolat"
        if title != self._tray_title:
            self._tray_title = title
            self.tray.title = title
            self.tray.update_menu()

    # ---- tray ----

    def _tray_menu(self) -> pystray.Menu:
        presets = lambda: self.desk.settings["presets"]
        connected = lambda _item: self.desk.status == "connected"
        return pystray.Menu(
            pystray.MenuItem("Megnyitás", lambda: self.show(), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: f"Ülő  ({presets()['sit']:.1f} cm)", lambda: self.desk.go_preset("sit"), enabled=connected),
            pystray.MenuItem(lambda _i: f"Álló  ({presets()['stand']:.1f} cm)", lambda: self.desk.go_preset("stand"), enabled=connected),
            pystray.MenuItem("Megállítás", lambda: self.desk.stop(), enabled=connected),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Kilépés", lambda: self.quit()),
        )


ICON_ICO = UI_DIR / "icon.ico"  # generated by tools/make_icon.py


def tray_image() -> Image.Image:
    return Image.open(UI_DIR / "icon.png")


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
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\LinakDeskApp")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
