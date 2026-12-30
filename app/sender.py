"""
sender.py: send a sliced file from Pi Slicer to a free printer.

Rules this file keeps, whatever the page does:
  - It only runs because someone pressed a button. Nothing here is automatic.
  - The printer is asked for its state again right before sending, and anything
    but a ready, idle printer is refused.
  - Starting needs a "the bed is clear" tick: a printer that finished a print is
    idle, but the print may still be on it.
  - One send at a time per printer, and none for two minutes after a start, so a
    double press can't start twice while the printer is still waking up.
  - A file only goes to a printer it was sliced for.

Two ways to send:
  1. The printer Pi Slicer itself is set up for: through Pi Slicer, which knows
     about ACE slots, leveling, flow calibration and drying.
  2. Any other Moonraker printer: a plain upload (and start). No extra options,
     because there the slicer profile's start G-code decides about leveling.
"""
import json
import os
import tempfile
import threading
import time
from urllib.parse import urlparse

import httpx

from . import config
from .addons import AddonError, PiSlicer, Spoolman

FREE = ("standby", "complete", "cancelled")
HOLD = 120                       # seconds after a start in which no second one is accepted
MIN_MINUTES, MAX_MINUTES, MIN_TEMP = 30, 24 * 60, 35          # the same limits as Pi Slicer's ace.py
CAREFUL = 45                     # drying temperature for a material Pi Slicer has no preset for
CHOICES = config.DATA_DIR / "choices.json"
_choices_lock = threading.Lock()


# --- last choices, per printer -------------------------------------------------

def choices(printer_id: str) -> dict:
    try:
        return json.loads(CHOICES.read_text()).get(printer_id) or {}
    except (OSError, ValueError):
        return {}


def _remember(printer_id: str, new: dict) -> None:
    with _choices_lock:
        try:
            everything = json.loads(CHOICES.read_text())
        except (OSError, ValueError):
            everything = {}
        old = everything.get(printer_id) or {}
        # The temperature is remembered per limit, so 65 for PETG never comes
        # back as the suggestion for a box with PLA in it.
        everything[printer_id] = {**old, **new, "temps": {**(old.get("temps") or {}), **(new.get("temps") or {})}}
        tmp = CHOICES.with_suffix(".tmp")
        tmp.write_text(json.dumps(everything, indent=2))
        tmp.replace(CHOICES)


# --- what is possible --------------------------------------------------------------

def refusal(w, status: dict) -> str:
    """Why this printer can't take a print right now. '' if it can."""
    if not status.get("online"):
        return "The printer is off or not answering"
    if status["state"] in ("printing", "paused"):
        return "The printer is busy"
    if not status.get("ready") or status["state"] not in FREE:
        return "The printer reports a problem. Look at its screen first."
    if time.time() < w.hold_until:
        return "A print was just sent. Give the printer two minutes to show it."
    return ""


async def is_own(w, slicer: PiSlicer) -> bool:
    """Is this the printer Pi Slicer is set up for? Compared by address."""
    theirs = urlparse(((await slicer.get("/api/settings")).get("settings") or {}).get("moonraker_url") or "")
    ours = urlparse(w.cfg["url"])
    ports = {theirs.port or 80, ours.port or 80}
    # The same machine on 7125 and on 80 (its web page passes calls on) is one
    # printer. Two other ports are two printers run by one computer.
    return bool(theirs.hostname) and theirs.hostname == ours.hostname and (len(ports) == 1 or 80 in ports)


def wrong_printer(w, job: dict, own: bool) -> str:
    wants, machine = w.cfg["accepts"].lower(), str(job.get("machine") or "")
    if wants:
        return "" if wants in machine.lower() else f"This file was sliced for {machine or 'another printer'}"
    # Pi Slicer's own printer needs no setting: the same send works from Pi Slicer.
    return "" if own else f"Fill in \"Takes files sliced for\" for {w.cfg['name']} in Settings first"


def _preset(material: str, presets: dict):
    """PLA+ and PETG-CF dry like PLA and PETG: the longest preset name it starts with."""
    m = (material or "").upper()
    best = max((k for k in presets if m.startswith(k)), key=len, default=None)
    return presets[best][0] if best else CAREFUL


def drying(box: dict, presets: dict) -> dict:
    """
    The highest temperature that is fine for EVERY filament in this ACE. All four
    spools share one warm box, so PETG's 65 C would soften a PLA spool next to it.
    The temperatures are Pi Slicer's presets, and the unit's own limit still counts.
    """
    limit, why = box.get("max_temp") or CAREFUL, ""
    for s in box.get("slots") or []:
        if not s.get("empty"):
            t = _preset(s.get("type"), presets)
            if t < limit:
                limit, why = t, f"slot {s['index'] + 1} holds {s.get('type') or 'an unknown filament'}"
    return {"min": MIN_TEMP, "max": limit, "why": why, "now": box.get("temp"), "already": bool(box.get("drying"))}


def _hours_of(job: dict) -> int:
    """The print's length in minutes, rounded up to half hours, like Pi Slicer does."""
    seconds = (job.get("stats") or {}).get("seconds") or 4 * 3600
    return min(MAX_MINUTES, max(MIN_MINUTES, -(-int(seconds) // 1800) * 30))


async def _job(slicer: PiSlicer, job_id: str) -> dict:
    job = await slicer.get(f"/api/jobs/{job_id}")
    if job.get("status") != "done":
        raise AddonError("Pi Slicer hasn't finished this file")
    return job


async def _ace(slicer: PiSlicer) -> dict:
    """Pi Slicer's look at the ACE: {ok, error, boxes, presets}. Never raises."""
    try:
        return await slicer.get("/api/ace")
    except AddonError as e:
        return {"ok": False, "error": str(e), "boxes": [], "presets": {}}


async def options(w, slicer: PiSlicer, spoolman: Spoolman, job_id: str) -> dict:
    """Everything the send screen shows for this file on this printer."""
    job = await _job(slicer, job_id)
    own = await is_own(w, slicer)
    status = await w.printer.status()
    stats = job.get("stats") or {}
    out = {"file": job.get("gcode"), "machine": job.get("machine"), "grams": stats.get("grams"), "time": stats.get("time"),
           "refused": refusal(w, status) or wrong_printer(w, job, own), "kobra": False, "saved": choices(w.cfg["id"])}
    if not own or not (await slicer.get("/api/features")).get("kobra_s1"):
        return out
    material = await slicer.material(job.get("filament") or "")
    out.update(kobra=True, material=material, slots=[], ace_error="", dry=None, print_minutes=_hours_of(job))
    ace = await _ace(slicer)
    if not ace.get("ok") or not ace.get("boxes"):
        out["ace_error"] = ace.get("error") or "The printer reports no ACE"
        return out
    # Pi Slicer's start command only counts slots within the first ACE.
    box = ace["boxes"][0]
    spools = await spoolman.get()
    by_slot = {g["slot"]: g["spool_id"] for g in (w.ace or {}).get("gates") or []}
    for s in box.get("slots") or []:
        if not s.get("empty"):
            out["slots"].append({"index": s["index"], "type": s.get("type") or "", "color": s.get("color") or "",
                                 "loaded": bool(s.get("loaded")), "spool": spools.get(by_slot.get(s["index"] + 1))})
    # Start on the spool the file was sliced for, else the first slot with its material.
    wanted = (job.get("spool") or {}).get("id")
    pick = next((s for s in out["slots"] if wanted and s["spool"] and s["spool"]["id"] == wanted), None) \
        or next((s for s in out["slots"] if material and s["type"].upper() == material), None)
    out["slot"] = pick["index"] if pick else None
    out["dry"] = drying(box, ace.get("presets") or {})
    return out


# --- sending ---------------------------------------------------------------------------

async def send(w, slicer: PiSlicer, job_id: str, want: dict) -> dict:
    """want: {start, bed_clear, level, flow, slot, dry: {temp, minutes} or null}"""
    if w.sending.locked():
        raise AddonError("A file is already being sent to this printer")
    async with w.sending:
        start = bool(want.get("start"))
        if start and not want.get("bed_clear"):
            raise AddonError("Check that the bed is clear, then tick the box")
        job = await _job(slicer, job_id)
        own = await is_own(w, slicer)
        problem = wrong_printer(w, job, own) or refusal(w, await w.printer.status())
        if problem:
            raise AddonError(problem)
        if not own:
            return await _plain(w, slicer, job, start)
        if not start:
            await slicer.post(f"/api/jobs/{job_id}/send", {"start": False})
            return {"message": "The file is on the printer"}
        if not (await slicer.get("/api/features")).get("kobra_s1"):
            w.hold_until = time.time() + HOLD
            await slicer.post(f"/api/jobs/{job_id}/send", {"start": True})
            return {"message": "Sent. The print is starting."}
        return await _kobra(w, slicer, job_id, want)


async def _kobra(w, slicer: PiSlicer, job_id: str, want: dict) -> dict:
    level, flow, dry = bool(want.get("level")), bool(want.get("flow")), want.get("dry")
    ace = await _ace(slicer)
    box = (ace.get("boxes") or [None])[0]
    slot = None
    if w.ace and not w.ace["connected"]:
        raise AddonError("The ACE isn't connected. Check its cable, then try again.")
    loaded = [s for s in (box or {}).get("slots") or [] if not s.get("empty")]
    if loaded:                         # checked again now: a spool may have been pulled since the page opened
        slot = next((s for s in loaded if s["index"] == want.get("slot")), None)
        if not slot:
            raise AddonError("Pick an ACE slot that has a spool in it")
        slot = {"index": slot["index"], "type": slot.get("type") or "", "color": slot.get("color") or ""}
    if dry:
        if not box:
            raise AddonError(f"Can't dry: {ace.get('error') or 'the printer reports no ACE'}")
        limit = drying(box, ace.get("presets") or {})
        try:
            temp, minutes = int(dry["temp"]), int(dry["minutes"])
        except (KeyError, TypeError, ValueError):
            raise AddonError("Give a drying temperature and time")
        if not limit["min"] <= temp <= limit["max"]:
            raise AddonError(f"Drying has to be {limit['min']} to {limit['max']}°C" + (f", because {limit['why']}" if limit["why"] else ""))
        if not MIN_MINUTES <= minutes <= MAX_MINUTES:
            raise AddonError("Drying has to be between half an hour and 24 hours")

    # From here the printer may start, even if the answer gets lost on the way.
    w.hold_until = time.time() + HOLD
    try:
        # "dry" stays off here: Pi Slicer would pick the temperature by itself,
        # and this screen shows and limits it. It's started right after instead.
        await slicer.post(f"/api/jobs/{job_id}/send", {"start": True, "level": level, "flow": flow, "dry": False, "slot": slot})
    except AddonError as e:
        if "too long" not in str(e):
            w.hold_until = 0           # a clear no: trying again is fine
        raise
    said = ["Sent. " + (f"It prints from slot {slot['index'] + 1}" if slot else "It prints with what's loaded")
            + (", after " + " and ".join(x for x in (level and "leveling the bed", flow and "flow calibration") if x) if level or flow else "") + "."]
    out = {}
    save = {"level": level, "flow": flow, "dry": bool(dry)}
    if dry:
        save.update(minutes="print" if dry.get("as_print") else minutes, temps={str(limit["max"]): temp})
        try:                           # the print is on its way: a dryer problem is reported next to it
            r = await slicer.post("/api/ace/dry", {"box": box["id"], "temp": temp, "minutes": minutes, "model_id": box.get("model_id")})
            said.append(f"The ACE dries at {r['temp']}°C for {r['minutes'] / 60:g} hours.")
        except (AddonError, KeyError) as e:
            out["dry_error"] = f"The dryer didn't start: {e}"
    _remember(w.cfg["id"], save)
    return {"message": " ".join(said), **out}


async def _plain(w, slicer: PiSlicer, job: dict, start: bool) -> dict:
    """Upload to a Moonraker printer, the way any slicer does."""
    tmp_dir = config.DATA_DIR / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=tmp_dir, suffix=".gcode")
    try:
        with os.fdopen(fd, "wb") as f:
            await slicer.download(job["id"], f)
        if start:
            # A long download may have passed: look once more.
            problem = refusal(w, await w.printer.status())
            if problem:
                raise AddonError(problem)
            w.hold_until = time.time() + HOLD
        with open(tmp, "rb") as f:
            started = await w.printer.upload(f, job.get("gcode") or "print.gcode", start)
    except httpx.HTTPError:
        raise AddonError("The upload didn't finish. Look at the printer before you try again.")
    except ValueError as e:
        w.hold_until = 0
        raise AddonError(str(e))
    finally:
        os.unlink(tmp)
    if start and not started:
        w.hold_until = 0
        raise AddonError("The file is on the printer, but it didn't start printing")
    return {"message": "Sent. The print is starting." if start else "The file is on the printer"}
