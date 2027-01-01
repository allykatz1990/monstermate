"""
sender.py: send a sliced file to a free printer. The file is one of Pi Slicer's jobs
or a project file from your computer (projects.py).

Rules this file keeps, whatever the page does:
  - It only runs because someone pressed a button. Nothing here is automatic.
  - The printer is asked for its state again right before sending, and anything
    but a ready, idle printer is refused.
  - Starting needs a "the bed is clear" tick: a printer that finished a print is
    idle, but the print may still be on it.
  - One send at a time per printer, and none for two minutes after a start, so a
    double press can't start twice while the printer is still waking up.
  - A file only goes to a printer it was sliced for.

Three ways to send:
  1. A Pi Slicer job to the printer Pi Slicer is set up for: through Pi Slicer,
     which knows about ACE slots, leveling, flow calibration and drying.
  2. A project file to a Kobra with an ACE: the same start message, sent from here
     (lan.py), because Pi Slicer can only send its own jobs.
  3. Everything else: a plain Moonraker upload (and start). No extra options,
     because there the slicer profile's start G-code decides about leveling.
1 and 2 share their checks and their screen; only the class that talks differs.

Before any of them starts a print, _warn_house() can tell another system that a big
load is coming, so an off-grid battery charger can make room for the bed heater. It has
to happen here and not in the G-code: with leveling on, a Kobra S1 heats its bed on the
start command itself, before it reads the first line of the file.
"""
import asyncio
import json
import os
import secrets
import socket
import tempfile
import threading
import time
from urllib.parse import urlparse

import httpx

from . import config, lan, projects
from .addons import AddonError, NoAnswer, PiSlicer, Spoolman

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


def remember(printer_id: str, new: dict) -> None:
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


def wanted_drying(dry: dict, limit: dict) -> tuple[int, int]:
    """Temperature and minutes from the page, or a clear no. limit: from drying()."""
    try:
        temp, minutes = int(dry["temp"]), int(dry["minutes"])
    except (KeyError, TypeError, ValueError):
        raise AddonError("Give a drying temperature and time")
    if not limit["min"] <= temp <= limit["max"]:
        raise AddonError(f"Drying has to be {limit['min']} to {limit['max']}°C" + (f", because {limit['why']}" if limit["why"] else ""))
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise AddonError("Drying has to be between half an hour and 24 hours")
    return temp, minutes


def _minutes(seconds) -> int:
    """The print's length in minutes, rounded up to half hours, like Pi Slicer does."""
    seconds = seconds or 4 * 3600
    return min(MAX_MINUTES, max(MIN_MINUTES, -(-int(seconds) // 1800) * 30))


async def _job(slicer: PiSlicer, job_id: str) -> dict:
    job = await slicer.get(f"/api/jobs/{job_id}")
    if job.get("status") != "done":
        raise AddonError("Pi Slicer hasn't finished this file")
    return job


# --- the two ways to talk to a Kobra ---------------------------------------------------

class ViaPiSlicer:
    """A Pi Slicer job: Pi Slicer does the talking."""

    def __init__(self, slicer: PiSlicer, job_id: str):
        self.slicer, self.job_id = slicer, job_id

    async def ace(self) -> dict:
        """{ok, error, boxes, presets}. Never raises."""
        try:
            return await self.slicer.get("/api/ace")
        except AddonError as e:
            return {"ok": False, "error": str(e), "boxes": [], "presets": {}}

    async def start(self, slot, level: bool, flow: bool):
        # "dry" stays off here: Pi Slicer would pick the temperature by itself, and
        # this screen shows and limits it. Drying is started right after instead.
        await self.slicer.post(f"/api/jobs/{self.job_id}/send", {"start": True, "level": level, "flow": flow, "dry": False, "slot": slot})

    async def dry(self, box: dict, temp: int, minutes: int) -> dict:
        return await self.slicer.post("/api/ace/dry", {"box": box["id"], "temp": temp, "minutes": minutes, "model_id": box.get("model_id")})


async def lan_call(fn, *args):
    """The LAN Mode calls wait for the printer, so they run beside the rest."""
    try:
        return await asyncio.to_thread(fn, *args)
    except lan.NoAnswer:
        raise NoAnswer("The printer didn't answer. Look at it before you try again.")
    except (lan.LanError, OSError) as e:
        raise AddonError(str(e))


class ViaLan:
    """A project file: the same commands, from here."""

    def __init__(self, w, pid: str, fid: str):
        self.w, self.pid, self.fid, self.f = w, pid, fid, projects.file(pid, fid)

    async def ace(self) -> dict:
        try:
            return {"ok": True, **await lan_call(self.w.lan.status)}
        except AddonError as e:
            return {"ok": False, "error": str(e), "boxes": [], "presets": {}}

    async def start(self, slot, level: bool, flow: bool):
        if slot is None:               # the start message has to name a slot
            raise AddonError("No ACE slot can be picked, so this can't be started from here")
        name = projects.remote_name(self.pid, self.fid)
        await lan_call(self.w.lan.start_print, link(self.w, projects.disk(self.pid, self.f), name), self.f["md5"], self.f["size"],
                       name, slot, self.f.get("color") or "", level, flow, self.f.get("tool") or 0)

    async def dry(self, box: dict, temp: int, minutes: int) -> dict:
        return await lan_call(self.w.lan.start_drying, box["id"], temp, minutes, box.get("model_id"))


# The printer fetches a print from here itself. Each start makes one link with a
# random word in it that stops working after half an hour: {word: (file, name, until)}
_links: dict[str, tuple] = {}


def link(w, path, name: str) -> str:
    now = time.time()
    for old in [k for k, v in _links.items() if v[2] < now]:
        del _links[old]
    word = secrets.token_urlsafe(16)
    _links[word] = (path, name, now + 1800)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((urlparse(w.cfg["url"]).hostname, 9))      # sends nothing; it only shows which of this
        here = s.getsockname()[0]                            # machine's addresses the printer can reach
    return f"http://{here}:{os.getenv('PORT', '8095')}/api/printfile/{word}/{name}"


def linked(word: str, name: str):
    item = _links.get(word)
    return item[0] if item and item[1] == name and item[2] >= time.time() else None


# --- the send screen ------------------------------------------------------------------------

async def options(w, slicer: PiSlicer, spoolman: Spoolman, job_id: str) -> dict:
    """Everything the send screen shows for a Pi Slicer job on this printer."""
    job = await _job(slicer, job_id)
    own = await is_own(w, slicer)
    status = await w.printer.status()
    stats = job.get("stats") or {}
    out = {"file": job.get("gcode"), "machine": job.get("machine"), "grams": stats.get("grams"),
           "refused": refusal(w, status) or wrong_printer(w, job, own), "kobra": False, "saved": choices(w.cfg["id"]), "wait": _wait_s()}
    if own and (await slicer.get("/api/features")).get("kobra_s1"):
        out.update(await _kobra_options(w, spoolman, ViaPiSlicer(slicer, job_id), await slicer.material(job.get("filament") or ""),
                                        (job.get("spool") or {}).get("id"), stats.get("seconds")))
    return out


async def file_options(w, only_one: bool, spoolman: Spoolman, pid: str, fid: str) -> dict:
    """The same for a project file. only_one: this is the only printer there is."""
    f = projects.file(pid, fid)
    status = await w.printer.status(ace=True)       # asked now: right after a start, w.ace isn't known yet
    out = {"file": f["name"], "machine": f["machine"], "grams": f["grams"],
           "refused": refusal(w, status) or wrong_machine(w, f, only_one), "kobra": False, "saved": choices(w.cfg["id"]), "wait": _wait_s()}
    if (status.get("ace") or w.ace) and not out["refused"]:
        out.update(await _kobra_options(w, spoolman, ViaLan(w, pid, fid), f["material"], None, f["seconds"]))
        if f["filaments"] != 1:
            out["no_start"] = SEVERAL
        elif not out["slots"]:
            out["no_start"] = (out["ace_error"] or "Every ACE slot is empty") + ". Without a slot this can't be started from here."
    return out


SEVERAL = "This file uses more than one filament, and this screen can only pick one slot. Use Send only, then start it on the printer's screen."


def wrong_machine(w, f: dict, only_one: bool) -> str:
    """Project files say themselves which printer they were sliced for."""
    if w.cfg["accepts"] and f["machine"]:
        return wrong_printer(w, f, False)
    if only_one:
        return ""
    return wrong_printer(w, f, False) or "This file doesn't say which printer it was sliced for"


async def _kobra_options(w, spoolman: Spoolman, via, material: str, wanted, seconds) -> dict:
    """The ACE part of the screen. wanted: the spool the file was sliced for, if known."""
    out = {"kobra": True, "material": material, "slots": [], "slot": None, "ace_error": "", "dry": None, "print_minutes": _minutes(seconds)}
    ace = await via.ace()
    if not ace.get("ok") or not ace.get("boxes"):
        out["ace_error"] = ace.get("error") or "The printer reports no ACE"
        return out
    # The start command only counts slots within the first ACE.
    box = ace["boxes"][0]
    spools = await spoolman.get()
    by_slot = {g["slot"]: g["spool_id"] for g in (w.ace or {}).get("gates") or []}
    for s in box.get("slots") or []:
        if not s.get("empty"):
            out["slots"].append({"index": s["index"], "type": s.get("type") or "", "color": s.get("color") or "",
                                 "loaded": bool(s.get("loaded")), "spool": spools.get(by_slot.get(s["index"] + 1))})
    # Start on the spool the file was sliced for, else the first slot with its material.
    pick = next((s for s in out["slots"] if wanted and s["spool"] and s["spool"]["id"] == wanted), None) \
        or next((s for s in out["slots"] if material and s["type"].upper() == material), None)
    out["slot"] = pick["index"] if pick else None
    out["dry"] = drying(box, ace.get("presets") or {})
    return out


# --- sending ---------------------------------------------------------------------------

async def _tell(url: str) -> bool:
    """One empty POST, what a Home Assistant webhook expects. Whether it got there."""
    try:
        async with httpx.AsyncClient(timeout=4, trust_env=False) as c:
            return (await c.post(url)).is_success
    except httpx.HTTPError:
        return False


async def _warn_house(w) -> str:
    """
    Call right before a print starts. Tells the address from Settings that the bed is
    about to heat, and gives it BEFORE_START_WAIT seconds. Returns a sentence for the
    page, or ''. A house that doesn't answer never stops a print.

    It's told twice, before and after the wait. Home Assistant holds the charger down
    for a fixed time counted from the last call, and after the start command the printer
    still has to fetch the file before it shows up there as printing.
    """
    url = config.load()["before_start_url"]
    if not url:
        return ""
    if not await _tell(url):
        return "The \"before a print starts\" address didn't answer, so it started without waiting."
    await asyncio.sleep(config.BEFORE_START_WAIT)
    # Someone may have used the printer's own screen in the meantime.
    problem = refusal(w, await w.printer.status())
    if problem:
        raise AddonError(problem)
    await _tell(url)
    return ""


def _wait_s() -> int:
    """For the send screen: how long the start is held back. 0 if nobody is told."""
    return round(config.BEFORE_START_WAIT) if config.load()["before_start_url"] else 0


def _first_checks(w, want: dict) -> bool:
    """What every send starts with. Returns whether the print should start."""
    if w.sending.locked():
        raise AddonError("Something is already being sent to this printer. Try again in a moment.")
    if want.get("start") and not want.get("bed_clear"):
        raise AddonError("Check that the bed is clear, then tick the box")
    return bool(want.get("start"))


async def send(w, slicer: PiSlicer, job_id: str, want: dict) -> dict:
    """A Pi Slicer job. want: {start, bed_clear, level, flow, slot, dry: {temp, minutes} or null}"""
    start = _first_checks(w, want)
    async with w.sending:
        job = await _job(slicer, job_id)
        own = await is_own(w, slicer)
        problem = wrong_printer(w, job, own) or refusal(w, await w.printer.status())
        if problem:
            raise AddonError(problem)
        if not own:
            return await _fetch_and_send(w, slicer, job, start)
        if not start:
            await slicer.post(f"/api/jobs/{job_id}/send", {"start": False})
            return {"message": "The file is on the printer"}
        if not (await slicer.get("/api/features")).get("kobra_s1"):
            note = await _warn_house(w)
            w.hold_until = time.time() + HOLD
            await slicer.post(f"/api/jobs/{job_id}/send", {"start": True})
            return {"message": " ".join(x for x in ("Sent. The print is starting.", note) if x)}
        return await _kobra(w, ViaPiSlicer(slicer, job_id), want)


async def send_file(w, only_one: bool, pid: str, fid: str, want: dict) -> dict:
    """A project file, with the same choices."""
    start = _first_checks(w, want)
    async with w.sending:
        f = projects.file(pid, fid)
        status = await w.printer.status(ace=True)
        problem = wrong_machine(w, f, only_one) or refusal(w, status)
        if problem:
            raise AddonError(problem)
        if not projects.disk(pid, f).is_file():
            raise AddonError("This file is gone from the disk. Add it again.")
        ace = status.get("ace") or w.ace
        if start and ace:
            if not ace["connected"]:
                raise AddonError("The ACE isn't connected. Check its cable, then try again.")
            if f["filaments"] != 1:
                raise AddonError(SEVERAL)
            return await _kobra(w, ViaLan(w, pid, fid), want)
        return await _upload(w, projects.disk(pid, f), projects.remote_name(pid, fid), start)


async def _kobra(w, via, want: dict) -> dict:
    level, flow, dry = bool(want.get("level")), bool(want.get("flow")), want.get("dry")
    if w.ace and not w.ace["connected"]:
        raise AddonError("The ACE isn't connected. Check its cable, then try again.")
    ace = await via.ace()
    box = (ace.get("boxes") or [None])[0]
    slot = None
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
        temp, minutes = wanted_drying(dry, limit)

    note = await _warn_house(w)
    # From here the printer may start, even if the answer gets lost on the way.
    w.hold_until = time.time() + HOLD
    try:
        await via.start(slot, level, flow)
    except NoAnswer:
        raise                          # it may be starting: the hold stays
    except AddonError:
        w.hold_until = 0               # a clear no: trying again is fine
        raise
    said = ["Sent. " + (f"It prints from slot {slot['index'] + 1}" if slot else "It prints with what's loaded")
            + (", after " + " and ".join(x for x in (level and "leveling the bed", flow and "flow calibration") if x) if level or flow else "") + "."]
    if note:
        said.append(note)
    out = {}
    save = {"level": level, "flow": flow, "dry": bool(dry)}
    if dry:
        save.update(minutes="print" if dry.get("as_print") else minutes, temps={str(limit["max"]): temp})
        try:                           # the print is on its way: a dryer problem is reported next to it
            r = await via.dry(box, temp, minutes)
            said.append(f"The ACE dries at {r['temp']}°C for {r['minutes'] / 60:g} hours.")
        except (AddonError, KeyError) as e:
            out["dry_error"] = f"The dryer didn't start: {e}"
    remember(w.cfg["id"], save)
    return {"message": " ".join(said), **out}


async def _fetch_and_send(w, slicer: PiSlicer, job: dict, start: bool) -> dict:
    """A Pi Slicer job for another printer: get the file here first."""
    fd, tmp = tempfile.mkstemp(dir=projects.TMP, suffix=".gcode")
    try:
        with os.fdopen(fd, "wb") as f:
            await slicer.download(job["id"], f)
        problem = refusal(w, await w.printer.status())       # a long download may have passed: look once more
        if problem:
            raise AddonError(problem)
        return await _upload(w, tmp, job.get("gcode") or "print.gcode", start)
    finally:
        os.unlink(tmp)


async def _upload(w, path, name: str, start: bool) -> dict:
    """To a Moonraker printer, the way any slicer does."""
    note = ""
    if start:
        note = await _warn_house(w)
        w.hold_until = time.time() + HOLD
    try:
        with open(path, "rb") as f:
            started = await w.printer.upload(f, name, start)
    except httpx.HTTPError:
        raise AddonError("The upload didn't finish. Look at the printer before you try again.")
    except ValueError as e:
        w.hold_until = 0
        raise AddonError(str(e))
    if start and not started:
        w.hold_until = 0
        raise AddonError("The file is on the printer, but it didn't start printing")
    return {"message": " ".join(x for x in ("Sent. The print is starting.", note) if x) if start else "The file is on the printer"}
