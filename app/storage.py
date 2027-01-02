"""
storage.py: the air in the box where the spools are kept, from a sensor of yours.

Home Assistant (or anything else) sends the readings here, every few minutes. MonsterMate
never asks for them, so it needs no key to your home. README, "The air in your storage box",
has the lines for Home Assistant.

Only the last reading is kept. It's also in a small file, so it's still there after an update
or a restart. Without that the page showed nothing until Home Assistant's next report, up to
five minutes later, which looked like the sensor was gone.
"""
import json
import math
import time

from . import config

OLD = 3 * 3600                   # a reading from before this is shown as old
KEPT = config.DATA_DIR / "storage.json"


def _kept() -> dict | None:
    """The reading from before the restart. A missing or broken file is no reading, never an error."""
    try:
        r = json.loads(KEPT.read_text())
        return {"unit": "F" if r["unit"] == "F" else "C", "at": float(r["at"]),
                **{k: None if r[k] is None else float(r[k]) for k in ("temperature", "humidity", "battery")}}
    except (OSError, ValueError, KeyError, TypeError):
        return None


_last: dict | None = _kept()     # the newest reading


def _number(value, low: float, high: float):
    """A sensible number, or None. Sensors also say "unknown" and "unavailable"."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and low <= n <= high else None


def take(body: dict) -> bool:
    """
    {temperature, unit: "F" or "C", humidity, battery, age}. All but one of temperature and
    humidity may be missing. age: how many seconds ago the sensor itself last said something.
    It matters: Home Assistant goes on sending the last value of a sensor whose battery died.
    Without a usable number the reading from before stays, and gets old.
    """
    global _last
    temp, damp = _number(body.get("temperature"), -60, 200), _number(body.get("humidity"), 0, 100)
    if temp is None and damp is None:
        return False
    _last = {"temperature": temp, "unit": "F" if "F" in str(body.get("unit") or "C").upper() else "C", "humidity": damp,
             "battery": _number(body.get("battery"), 0, 100), "at": time.time() - (_number(body.get("age"), 0, 10 ** 9) or 0)}
    try:                                       # written aside and swapped in: a power cut can't leave half a file
        tmp = KEPT.with_suffix(".tmp")
        tmp.write_text(json.dumps(_last))
        tmp.replace(KEPT)
    except OSError:
        pass                                   # a full disk: the page still has the reading from memory
    return True


def now() -> dict | None:
    """The last reading, and whether it is too old to trust. None if nothing was ever sent."""
    return {**_last, "old": time.time() - _last["at"] > OLD} if _last else None
