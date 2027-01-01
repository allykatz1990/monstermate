"""
storage.py: the air in the box where the spools are kept, from a sensor of yours.

Home Assistant (or anything else) sends the readings here, every few minutes. MonsterMate
never asks for them, so it needs no key to your home. README, "The air in your storage box",
has the lines for Home Assistant.

Only the last reading is kept, in memory: after a restart the next one is minutes away.
"""
import math
import time

OLD = 3 * 3600                   # a reading from before this is shown as old
_last: dict | None = None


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
    return True


def now() -> dict | None:
    """The last reading, and whether it is too old to trust. None if nothing was ever sent."""
    return {**_last, "old": time.time() - _last["at"] > OLD} if _last else None
