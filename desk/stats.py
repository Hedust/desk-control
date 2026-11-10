"""Daily sitting / standing / walking time, persisted in %APPDATA%\\LinakDesk\\stats.json."""

import ctypes
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from .settings import DATA_DIR

STATS_FILE = DATA_DIR / "stats.json"
MAX_GAP_S = 60  # longer gaps between ticks (sleep, hang) are not counted
KEEP_DAYS = 60
WALK_KEYS = ("walk", "walk_m", "steps", "kcal")  # walk = seconds, walk_m = meters
SAME_RUN_S = 5  # run start times this close are the same run (start = clock - pad's elapsed time)


class StatsTracker:
    def __init__(self, path: Path = STATS_FILE):
        self.path = path
        self.days: dict[str, dict] = {}
        self._last_tick: float | None = None
        self._dirty_since_save = 0.0
        try:
            self.days = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def _day(self, today: date | None) -> dict:
        return self.days.setdefault((today or date.today()).isoformat(), {})

    def tick(self, now: float, posture: str | None, active: bool, today: date | None = None) -> None:
        """Credit the time since the previous tick to `posture` ("sit"/"stand").

        posture None (nothing connected) or active False (user idle) -> time is skipped.
        "walk" only blocks sit/stand: walking time comes from the pad's own counters (add_walk).
        """
        last, self._last_tick = self._last_tick, now
        if last is None or posture not in ("sit", "stand") or not active:
            return
        elapsed = now - last
        if elapsed <= 0 or elapsed > MAX_GAP_S:
            return
        day = self._day(today)
        day[posture] = day.get(posture, 0.0) + elapsed
        self._dirty_since_save += elapsed

    def add_walk(self, delta: dict, today: date | None = None) -> None:
        """Add increments of the pad's counters: elapsed_s, distance_m, steps, kcal."""
        day = self._day(today)
        for key, src in zip(WALK_KEYS, ("elapsed_s", "distance_m", "steps", "kcal")):
            day[key] = day.get(key, 0.0) + delta.get(src, 0)
        self._dirty_since_save += delta.get("elapsed_s", 0)

    def upsert_run(self, run: dict) -> None:
        """Store or update one walk ("run") in the list of the day it started on."""
        # Filed by its own start date: the pad keeps reporting the last walk, also after midnight.
        runs = self.days.setdefault(run["start"][:10], {}).setdefault("runs", [])
        start = datetime.fromisoformat(run["start"])
        elapsed = run.get("elapsed_s", 0)

        def same_start(old: dict) -> bool:
            return abs((datetime.fromisoformat(old["start"]) - start).total_seconds()) <= SAME_RUN_S

        def continued(old: dict) -> bool:
            # After an app restart the start (clock - pad's elapsed time) can drift by more than SAME_RUN_S.
            # A run that overlaps an older one and is at least as long is that run, seen again.
            old_start = datetime.fromisoformat(old["start"])
            old_elapsed = old.get("elapsed_s", 0)
            overlaps = start <= old_start + timedelta(seconds=old_elapsed) and old_start <= start + timedelta(seconds=elapsed)
            return overlaps and elapsed >= old_elapsed

        for same in (same_start, continued):  # an exact match wins over an overlap
            for i, old in enumerate(runs):
                if same(old):
                    runs[i] = {**run, "start": old["start"]}
                    return
        runs.append(run)

    def runs(self, today: date | None = None) -> list[dict]:
        day = (today or date.today()).isoformat()
        # The start check hides walks that older versions filed under the following day.
        return [r for r in self.days.get(day, {}).get("runs", []) if r["start"].startswith(day)]

    def summary(self, days: int = 7, today: date | None = None) -> list[dict]:
        today = today or date.today()
        out = []
        for i in range(days - 1, -1, -1):
            d = today - timedelta(days=i)
            rec = self.days.get(d.isoformat(), {})
            out.append({"date": d.isoformat(), **{k: round(rec.get(k, 0.0)) for k in ("sit", "stand", *WALK_KEYS)}})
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
