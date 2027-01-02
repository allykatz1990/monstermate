"""
batch.py: many STL files of a project, sliced one after the other by Pi Slicer.

What each file needs is read from the project's guides (guide.py) and shown for you to check
and change. Everything about the printer comes from the profiles in Pi Slicer: which printers
there are, how big the bed is, and which print and filament profiles suit them. Nothing here
knows a particular printer.

The page lays the parts out on beds (static/layout.js). Batches then hands Pi Slicer one plate
at a time and puts each finished file in the project. It remembers where it is, so closing the
page or restarting the Pi loses nothing. It only makes files: nothing here can start a print.
"""
import asyncio
import datetime
import functools
import json
import logging
import math
import os
import pathlib
import re
import struct

from . import config, gcode, guide, projects, share, threemf
from .addons import AddonError, Away, NoAnswer

log = logging.getLogger("monstermate.batch")
FILE = config.DATA_DIR / "batches.json"
TICK_S = float(os.getenv("BATCH_TICK_S", "3"))       # how often to ask Pi Slicer how far it is


def _triangles(raw: bytes):
    """The triangles of an STL, of the binary or the text kind: ((x, y, z), (x, y, z), (x, y, z))."""
    n = int.from_bytes(raw[80:84], "little") if len(raw) >= 84 else 0
    if n and len(raw) == 84 + 50 * n:
        for t in struct.iter_unpack("<12fH", raw[84:]):          # the first three numbers only say which way it faces
            yield t[3:6], t[6:9], t[9:12]
    else:                                                        # "vertex 1 2 3", three lines to a triangle
        corners = (tuple(map(float, line.split()[1:4])) for line in raw.decode("ascii", "replace").splitlines() if line.strip().startswith("vertex"))
        yield from zip(corners, corners, corners)


@functools.lru_cache(maxsize=2000)
def _shape(path: str, _changed: float) -> tuple | None:
    """
    How big a part is and what it covers seen from above: ((x, y, z) in mm, rows). There is a row
    for every mm of y, each a flat list of from, to, from, to... in whole mm of x. The page packs
    the beds and draws them with it. None if the file can't be read.
    """
    try:
        tris = list(_triangles(pathlib.Path(path).read_bytes()))
        low, high = ([f(p[i] for t in tris for p in t) for i in range(3)] for f in (min, max))
    except (OSError, ValueError, struct.error, IndexError):
        return None
    size = tuple(round(h - lo, 1) for lo, h in zip(low, high))
    if not all(0 < s < 1e4 for s in size):
        return None
    rows = [[] for _ in range(max(1, math.ceil(size[1] - .05)))]
    for t in tris:
        flat = [(p[0] - low[0], p[1] - low[1]) for p in t]
        (ax, ay), (bx, by), (cx, cy) = flat
        if abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) < 1e-6:
            continue                       # it stands upright, so from above there's nothing to see
        for j in range(int(min(ay, by, cy)), min(len(rows), int(max(ay, by, cy)) + 1)):
            xs = [x for x, y in flat if j <= y <= j + 1]
            for (x0, y0), (x1, y1) in zip(flat, flat[1:] + flat[:1]):
                for edge in (j, j + 1):
                    if (y0 < edge) != (y1 < edge):
                        xs.append(x0 + (x1 - x0) * (edge - y0) / (y1 - y0))
            if xs:
                rows[j].append((int(min(xs)), math.ceil(max(xs) - 1e-3)))
    out = []
    for runs in rows:                      # join what touches
        line: list[int] = []
        for a, b in sorted(runs):
            if line and a <= line[-1]:
                line[-1] = max(line[-1], b)
            elif b > a:
                line += [a, b]
        out.append(tuple(line))
    return size, tuple(out)


def look(pid: str, folder: str, only: set[str] | None = None) -> dict:
    """The STL files of one batch, in the order of the guide, each with what was read for it. only: just these files, for one plate."""
    d = projects.detail(pid)
    files = [m for m in d["models"] if (folder in m["batches"] if only is None else m["id"] in only)]
    stem = {m["id"]: gcode._model(m["name"]) for m in files}
    # The guide next to the files knows best, then the ones for the whole project.
    docs = [x for x in d["docs"] if x["folder"] == folder] + [x for x in d["docs"] if not x["folder"] and folder]
    texts = [(x["name"], projects.there(pid, x["id"], "docs").read_text("utf-8", "replace")) for x in docs]
    folders = sorted({m["folder"] for m in d["models"]})
    names, where = sorted(set(stem.values())), folder if folder in folders else ""
    near = [(x["name"], t) for x, (_, t) in zip(docs, texts) if x["folder"] and x["folder"] == folder]
    read = guide.read(near, names, where, folders) if near else {}
    # A guide for the whole project only speaks for the files that the batch's own guide doesn't name: it may be about another boat
    read.update(guide.read(texts[len(near):], [n for n in names if n not in read], where, folders))
    # What was sliced before says best how many of each make this batch: the plates here, or else the list a shared project came with
    came = (projects.get(pid).get("plan") or {}).get("plates") or []
    own = [x for x in share.plates_of(pid) if x["stage"] == folder] if folder else []
    plan, unsure = share.needed(own or [x for x in came if x["stage"] == folder] or came), False
    for name in set(stem.values()) if plan else ():
        if own and threemf.plain(name) not in plan:
            continue                             # not sliced yet, like one that was added later: the guide decides
        g = read.setdefault(name, {"values": {}, "from": {}, "lies": "", "note": "", "doc": "", "order": 10 ** 5, "skip": ""})
        if n := plan.get(threemf.plain(name)):
            unsure = unsure or n[1] is None
            flipped = min(g["values"].get("mirrored") or 0, n[0]) if n[1] is None else 0        # not on the list, but the guide may say
            g["values"].update(count=n[0] - flipped, **({} if n[1] is None else {"mirrored": n[1]}))
            g["from"].update(count="plates", mirrored="plates")
            if n[2] in guide.MATERIALS and "material" not in g["values"]:
                g["values"]["material"], g["from"]["material"] = n[2], "plates"
        elif not g["skip"]:
            g["skip"] = "spare"
    out = []
    for m in files:
        path, known = projects.there(pid, m["id"], "models"), read.get(stem[m["id"]])
        size, rows = _shape(str(path), path.stat().st_mtime) or (None, None)
        out.append({"id": m["id"], "name": stem[m["id"]], "size": size, "rows": rows, "guide": known})
    out.sort(key=lambda r: (r["guide"] or {"order": 10 ** 9})["order"])
    # Worth a look before slicing: things a guide talks about that this can't set, or may have missed.
    used = {(r["guide"] or {}).get("doc") for r in out} - {"", None}
    texts = [(t, x) for t, x in texts if t in used] or texts           # a guide about other parts says nothing about these
    also = [word for word, find in (("mirrored parts", r"\bmirror"), ("brims", r"\bbrim"), ("fuzzy skin", r"\bfuzzy skin"), ("ironing", r"\bironing"))
            if any(re.search(find, t, re.I) for _, t in texts) or (unsure and word == "mirrored parts")]
    return {"also": also, "folder": folder, "docs": [t for t, _ in texts if t in used], "sliced": bool(own), "files": out}


NOZZLE = (150, 350)                              # °C, the range Pi Slicer takes for one job
SETS = ("walls", "infill_pct", "supports")       # what a part can have of its own, next to the print profile


def again(pid: str, fid: str, only: set[str]) -> dict:
    """What the batch screen shows to slice one plate again: its parts, and the profiles it was made with."""
    f = projects.file(pid, fid)
    b = look(pid, f["stage"], only)
    # Again means: like last time. A plate that a batch made here remembers its parts' own settings. One from before
    # that, or from a slicer on your computer, has its print profile and the guide of its own folder. A guide for the
    # whole project only tells the slicing of a first time: it must not quietly change the infill of a part you print again.
    own = {x["name"] for x in projects.detail(pid)["docs"] if x["folder"] and x["folder"] == f["stage"]}
    for r in b["files"]:
        g, last = r["guide"], (f.get("sets") or {}).get(r["name"])
        if g and (last is not None or g["doc"] not in own):
            g["values"] = {k: v for k, v in g["values"].items() if k not in SETS}
            g["note"] = ""
        if last:
            r["guide"] = g = g or {"values": {}, "from": {}, "lies": "", "note": "", "doc": "", "order": 0, "skip": ""}
            g["values"].update(last)
    # was.nozzle is what the old file prints at. was.picked is only there when you chose that yourself: one that came
    # from the filament profile stays with the profile, which you may have tuned since.
    return {**b, "was": {**gcode.profiles(projects.there(pid, fid), f.get("tool") or 0), "picked": f.get("nozzle")}, "printing": projects.printing(pid, fid)}


async def fetch(slicer, job_id: str, pid: str, place: tuple[str, ...] | None, instead: str | None = None, size: int = 0) -> tuple[str, dict]:
    """
    Put a finished file of Pi Slicer in a project. place: its folders and name. instead: the plate
    it replaces, which keeps its name and its place. That one stays as it is until the new file is
    here whole, so nothing is lost when the slicing or the copying fails. Answers (id, entry).
    """
    def where():
        if instead is None:
            return place
        if projects.printing(pid, instead):
            raise projects.ProjectError("This plate is printing right now. Do this again when it's done.")
        old = projects.file(pid, instead)
        return (*(x for x in old["stage"].split("/") if x), old["name"])
    projects.room_for(size)
    new = projects.Incoming(where()[-1])
    try:
        await slicer.download(job_id, new)
        parts = where()                          # once more: you may have renamed, printed or deleted it meanwhile
        await asyncio.to_thread(new.keep, pid, parts)
    except BaseException:
        new.drop()
        raise
    return projects._at(pid, "/".join(parts[:-1]), parts[-1])


# --- doing it ---------------------------------------------------------------------------------

def _count(v, low: int, high: int, what: str):
    """A whole number from the page, or None when the box was left empty."""
    if v is None or v == "":
        return None
    try:
        return max(low, min(high, int(v)))
    except (TypeError, ValueError, OverflowError):
        raise projects.ProjectError(f"{what} has to be a number")


def _heat(v) -> int | None:
    """The nozzle temperature for a plate, or None to leave it to the profile. A typing mistake is refused, never rounded."""
    got = _count(v, 0, 999, "The nozzle temperature")
    if got is not None and not NOZZLE[0] <= got <= NOZZLE[1]:
        raise projects.ProjectError(f"The nozzle temperature has to be between {NOZZLE[0]} and {NOZZLE[1]}°C")
    return got


def _plate(models: dict, sent: dict) -> dict:
    """One plate as the page sent it, checked."""
    parts = []
    for p in sent["parts"]:
        m = models.get(str(p["id"]))
        if not m:
            raise projects.ProjectError("One of these STL files isn't in the project anymore. Open the page again.")
        at = [{"x": float(a["x"]), "y": float(a["y"]), "spin": float(a.get("spin") or 0), **({"mirror": True} if a.get("mirror") is True else {})} for a in p["at"]]
        if not at or not all(math.isfinite(v) and v >= 0 for a in at for v in a.values()):
            raise ValueError
        own = {"walls": _count(p.get("walls"), 1, 20, "Walls"), "infill_pct": _count(p.get("infill_pct"), 0, 100, "Infill"),
               "supports": p["supports"] if isinstance(p.get("supports"), bool) else None}
        parts.append({"id": str(p["id"]), "name": gcode._model(m["name"]), "at": at, "settings": {k: v for k, v in own.items() if v is not None}})
    if not parts:
        raise ValueError
    return {"parts": parts, "status": "waiting", "nozzle": _heat(sent.get("nozzle")), **{k: str(sent.get(k) or "")[:200] for k in ("material", "filament", "process")}}


class Batches:
    """Every project's latest batch, and the one worker that slices them, a plate at a time."""

    def __init__(self, slicer):
        self.slicer = slicer                    # a function: the Settings page can change which Pi Slicer it is
        self.all: dict[str, dict] = {}
        self.picks: dict = {}                   # which profiles you took last, for each printer and material
        self._go = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        try:
            saved = json.loads(FILE.read_text())
            self.all, self.picks = saved["batches"], saved["picks"]
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError) as e:
            log.warning("the list of batches can't be read, starting a new one: %s", e)
        for b in self.all.values():
            for p in b["plates"]:
                if p["status"] == "sending":    # cut off before Pi Slicer had it all
                    p["status"] = "waiting"
        self._go.set()
        self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def _save(self) -> None:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"batches": self.all, "picks": self.picks}))
        tmp.replace(FILE)

    def show(self, pid: str) -> dict | None:
        """For the project's page."""
        b = self.all.get(pid)
        return b and {"stage": b["stage"], "again": bool(b.get("again")), "trouble": b.get("trouble"), "busy": self.busy(pid), "plates": [
            {"title": p["title"], "parts": sum(len(x["at"]) for x in p["parts"]), **{k: p.get(k) for k in ("status", "error", "fid", "seconds", "grams")}} for p in b["plates"]]}

    def busy(self, pid: str) -> bool:
        return any(p["status"] in ("waiting", "sending", "slicing") for p in (self.all.get(pid) or {"plates": []})["plates"])

    async def begin(self, pid: str, body: dict) -> dict:
        """
        body: {stage, machine, plates: [{material, filament, process, nozzle, parts: [{id, at: [{x, y, spin, mirror}], walls, infill_pct, supports}]}]}
        nozzle: °C for this plate, or null for the filament profile's own.
        again: the id of a plate that this one plate replaces when it's done. stage isn't needed then.
        """
        if self.busy(pid):
            raise projects.ProjectError("This project still has a batch on its way")
        try:
            models = projects.get(pid).get("models", {})
            plates = [_plate(models, p) for p in body["plates"]]
            machine, stage = str(body["machine"]), str(body.get("stage") or "").replace("/", " ").replace("\\", " ").strip(". ")[:80]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise projects.ProjectError("This batch can't be read. Open the page again.")
        if not 0 < len(plates) <= 200:
            raise projects.ProjectError("A batch has 1 to 200 plates")
        old = str(body["again"]) if body.get("again") else None
        if old:
            stage = projects.file(pid, old)["stage"]
            if len(plates) != 1:
                raise projects.ProjectError("These parts don't fit on one plate, so they can't replace one")
            if projects.printing(pid, old):
                raise projects.ProjectError("This plate is printing right now. Slice it again when it's done.")
        known = await self.slicer().get("/api/profiles")
        printer = next((m for m in known.get("machine") or [] if m["name"] == machine), None)
        if not printer:
            raise projects.ProjectError("Pi Slicer doesn't have this printer anymore. Open the page again.")
        if "bed" not in printer:
            raise projects.ProjectError("Pi Slicer needs its 0.5.0 update first, to slice a plate that is laid out here")
        for p in plates:                        # ASA parts must never end up on a PETG profile, whatever the page sent
            of = next((f.get("material") for f in known.get("filament") or [] if f["name"] == p["filament"]), None)
            if not p["material"] or str(of or "").upper() != p["material"].upper():
                raise projects.ProjectError(f"Pick a filament profile made of {p['material'] or 'the right material'} first")
        digits = len(str(len(plates)))
        for i, p in enumerate(plates):
            names = [x["name"] for x in p["parts"]]
            p["title"] = projects.shown(projects.file(pid, old)) if old else f"Plate {i + 1:0{digits}} {', '.join(names[:3])}{f' and {len(names) - 3} more' if len(names) > 3 else ''}"[:120]
            p["again"] = old
            self.picks.setdefault(machine, {})[p["material"]] = {"filament": p["filament"], "process": p["process"]}
        self.picks["last"] = machine
        self.all[pid] = {"stage": stage if stage or old else f"Batch {datetime.date.today():%b} {datetime.date.today().day}", "machine": machine, "plates": plates, "again": bool(old)}
        self._save()
        self._go.set()
        return self.show(pid)

    def change(self, pid: str, what: str) -> None:
        """stop: the plates that haven't begun. again: the ones that failed or were stopped. hide: put the list away."""
        b = self.all.get(pid)
        if not b:
            return
        if what == "hide" and not self.busy(pid):
            del self.all[pid]
        for p in b["plates"]:
            if what == "stop" and p["status"] == "waiting":
                p["status"] = "stopped"
            if what == "again" and p["status"] in ("failed", "stopped"):
                p.update(status="waiting", error=None, job=None)
        b["trouble"] = None
        self._save()
        self._go.set()

    async def _run(self) -> None:
        while True:
            # What Pi Slicer already has comes first, then the next one in line.
            line = [(pid, p) for state in ("slicing", "waiting") for pid, b in self.all.items() for p in b["plates"] if p["status"] == state]
            if not line:
                self._go.clear()
                await self._go.wait()
                continue
            pid, p = line[0]
            try:
                await self._one(pid, p)
                self._tell(pid, None)
            except (Away, NoAnswer) as e:       # Pi Slicer is off or restarting: the plate keeps its turn
                if p["status"] == "sending":
                    p["status"] = "waiting"
                self._tell(pid, "Pi Slicer isn't answering. This goes on by itself when it's back.")
                await asyncio.sleep(TICK_S * 5)
            except (AddonError, projects.ProjectError) as e:
                p.update(status="failed", error=str(e))
            except Exception as e:              # noqa: BLE001 - one bad plate must not stop the others
                log.exception("a plate of %s", pid)
                p.update(status="failed", error=f"Something went wrong: {e}")
            self._save()

    def forget(self, pid: str) -> None:
        """The project was deleted."""
        if self.all.pop(pid, None):
            self._save()

    def _tell(self, pid: str, trouble: str | None) -> None:
        if pid in self.all:
            self.all[pid]["trouble"] = trouble

    async def _one(self, pid: str, p: dict) -> None:
        b, slicer = self.all[pid], self.slicer()
        if p["status"] == "waiting":
            p["status"] = "sending"
            files = [(projects.there(pid, x["id"], "models").stem + ".stl", projects.there(pid, x["id"], "models")) for x in p["parts"]]
            up = await slicer.take(p["title"], files, [{"at": x["at"], "settings": x["settings"]} for x in p["parts"]])
            # Pi Slicer puts the temperature in this job's copy of the filament profile, so the profile itself never
            # changes. The first layer keeps the profile's own difference: 240 with 245 on it becomes 250 with 255.
            options = {"nozzle_temp": p["nozzle"]} if p.get("nozzle") else {}
            p["job"] = (await slicer.post("/api/slice", {"upload_id": up, "machine": b["machine"], "process": p["process"], "filament": p["filament"],
                                                         "material": p["material"], "remember": False, "options": options}))["job"]
            p["status"] = "slicing"
            self._save()
        while (job := await slicer.get(f"/api/jobs/{p['job']}"))["status"] in ("queued", "slicing"):
            await asyncio.sleep(TICK_S)
        if job["status"] != "done":
            raise AddonError(job.get("error") or "Pi Slicer couldn't slice it")
        fid, f = await fetch(slicer, p["job"], pid, None if p.get("again") else projects.split(f"{b['stage']}/{p['title']}.gcode"), p.get("again"), int(job.get("size") or 0))
        projects.remember(pid, fid, {x["name"]: x["settings"] for x in p["parts"]}, p.get("nozzle"))
        p.update(status="done", fid=fid, seconds=f["seconds"], grams=f["grams"])
