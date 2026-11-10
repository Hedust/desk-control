"""Settings persisted as JSON in %APPDATA%\\LinakDesk."""

import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "LinakDesk"
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULTS = {
    "device_address": None,  # remembered desk (BLE MAC)
    "device_name": None,
    "base_height_mm": None,  # None = read from the desk; set it if the shown height is off
    "presets": {"sit": 72.0, "stand": 110.0},  # cm
    "stand_threshold_cm": 95.0,  # above this the desk counts as "standing"
    "idle_minutes": 5,  # no keyboard/mouse input this long -> don't count time
    "pad_address": None,  # remembered walking pad (BLE MAC)
    "pad_name": None,
    "pad_speed": 2.0,  # km/h applied after the belt has started; remembers the last choice
    "pad_step_goal": 5000,  # daily step goal on the walking pad tab
    "pad_goal_notified": None,  # [date, goal] of the last "goal reached" notification
    "widget_open": False,  # the floating step goal widget
    "widget_pinned": True,  # kept above other windows
    "widget_pos": None,  # [x, y] where it was last left
}

# One settings dict is shared by the desk and pad controllers, which save from different threads.
_save_lock = threading.Lock()


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        data.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    data["presets"] = {**DEFAULTS["presets"], **(data.get("presets") or {})}
    return data


def save(data: dict) -> None:
    with _save_lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
