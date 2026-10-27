"""Daily sitting / standing time, persisted in %APPDATA%\\LinakDesk\\stats.json."""

import ctypes
import json
from datetime import date, timedelta
from pathlib import Path

from .settings import DATA_DIR

STATS_FILE = DATA_DIR / "stats.json"
MAX_GAP_S = 60  # longer gaps between ticks (sleep, hang) are not counted
KEEP_DAYS = 60


class StatsTracker:
    def __init__(self, path: Path = STATS_FILE):
        self.path = path
        self.days: dict[str, dict[str, float]] = {}
        self._last_tick: float | None = None
        self._dirty_since_save = 0.0
        try:
            self.days = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def tick(self, now: float, posture: str | None, active: bool, today: date | None = None) -> None:
        """Credit the time since the previous tick to `posture` ("sit"/"stand").

        posture None (desk not connected) or active False (user idle) -> time is skipped.
        """
        last, self._last_tick = self._last_tick, now
        if last is None or posture not in ("sit", "stand") or not active:
            return
        elapsed = now - last
        if elapsed <= 0 or elapsed > MAX_GAP_S:
            return
        day = self.days.setdefault((today or date.today()).isoformat(), {"sit": 0.0, "stand": 0.0})
        day[posture] = day.get(posture, 0.0) + elapsed
        self._dirty_since_save += elapsed

    def summary(self, days: int = 7, today: date | None = None) -> list[dict]:
        today = today or date.today()
        out = []
        for i in range(days - 1, -1, -1):
            d = today - timedelta(days=i)
            rec = self.days.get(d.isoformat(), {})
            out.append({"date": d.isoformat(), "sit": round(rec.get("sit", 0.0)), "stand": round(rec.get("stand", 0.0))})
        return out

    def save_if_due(self, every_s: float = 60) -> None:
        if self._dirty_since_save >= every_s:
            self.save()

    def save(self) -> None:
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        self.days = {k: v for k, v in self.days.items() if k >= cutoff}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.days, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        self._dirty_since_save = 0.0


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (Windows)."""
    info = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def posture_for(height_cm: float | None, threshold_cm: float) -> str | None:
    if height_cm is None:
        return None
    return "stand" if height_cm >= threshold_cm else "sit"
