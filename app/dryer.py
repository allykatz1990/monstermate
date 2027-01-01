"""
dryer.py: the ACE's dryer, by itself: start it, change it, stop it, with or without a print.

It uses the printer's own LAN Mode (lan.py), so it works for a Kobra without Pi Slicer.
The limits are the ones of the send screen (sender.drying): all four spools share one warm
box, so the filament that softens first decides how hot it may get.

Everything here only runs because someone pressed a button. Afterwards the ACE is asked
what it is really doing, because "I got your message" and "the heater is on" are two things.
"""
import asyncio
import contextlib

from . import sender
from .addons import AddonError, NoAnswer

LOOKS, PAUSE = 4, 1.5            # how often, and how many seconds apart, to ask whether it worked


async def _box(w) -> tuple[dict, dict]:
    """The first ACE as it is right now, and the temperatures that are fine for what's in it."""
    if not w.status.get("online"):
        raise AddonError("The printer is off or not answering")
    seen = await sender.lan_call(w.lan.status)
    if not seen["boxes"]:
        raise AddonError("The printer reports no ACE. Check its cable.")
    return seen["boxes"][0], sender.drying(seen["boxes"][0], seen["presets"])


async def options(w) -> dict:
    """What the little form needs: the limits, and what was chosen last time."""
    box, limit = await _box(w)
    saved = sender.choices(w.cfg["id"])
    temp, minutes = (saved.get("temps") or {}).get(str(limit["max"])), saved.get("dryer_minutes")
    if box["drying"]:                         # changing it starts from what it's doing now
        temp, minutes = box["target_temp"], ((w.ace or {}).get("dryer") or {}).get("minutes_left")
    half_hours = max(1, min(48, -(-int(minutes or 240) // 30)))
    return {**limit, "on": box["drying"], "temp": max(limit["min"], min(temp or limit["max"], limit["max"])), "minutes": half_hours * 30}


async def _until(w, on: bool) -> dict | None:
    """Ask the ACE until its dryer is on (or off). None if that doesn't happen."""
    for i in range(LOOKS):
        if i:
            await asyncio.sleep(PAUSE)
        box = (await sender.lan_call(w.lan.status))["boxes"][:1]
        if box and box[0]["drying"] == on:
            return box[0]
    return None


def _show(w, **now) -> None:
    """The page sees it at once; the next look at the printer (every 30 seconds) replaces it."""
    if w.ace and w.ace.get("dryer"):
        w.ace["dryer"] = {**w.ace["dryer"], **now}


async def _stop(w, box: dict) -> None:
    with contextlib.suppress(NoAnswer):       # no answer may still have worked: the look below tells
        await sender.lan_call(w.lan.stop_drying, box["id"])
    if not await _until(w, False):
        raise AddonError("The ACE got the message but is still drying. Stop it on the printer's screen.")
    _show(w, on=False, target=0, minutes_left=0)


async def change(w, want: dict) -> dict:
    """want: {"on": false}, or {"on": true, "temp": 60, "minutes": 240}. Answers a sentence for the page."""
    if w.sending.locked():
        raise AddonError("Something is already being sent to this printer. Try again in a moment.")
    async with w.sending:                     # so a print can't be sent in the middle of this
        box, limit = await _box(w)            # asked now: someone may have put in another spool
        if not want.get("on"):
            if box["drying"]:
                await _stop(w, box)
            _show(w, on=False, target=0, minutes_left=0)       # also when it had stopped by itself
            return {"message": "The dryer is off"}
        temp, minutes = sender.wanted_drying(want, limit)
        again = box["drying"]
        if again:                             # new settings only count from a fresh start
            await _stop(w, box)
        try:
            with contextlib.suppress(NoAnswer):
                await sender.lan_call(w.lan.start_drying, box["id"], temp, minutes, box["model_id"])
        except AddonError as e:
            raise AddonError(f"{'The dryer stopped, but did not start again. ' if again else ''}{e}")
        sender.remember(w.cfg["id"], {"dryer_minutes": minutes, "temps": {str(limit["max"]): temp}})
        if not await _until(w, True):
            raise AddonError("The ACE got the message but isn't drying yet. Look at the printer's screen.")
        _show(w, on=True, target=temp, minutes_left=minutes)
        return {"message": f"Drying at {temp}°C for {minutes / 60:g} hours"}
