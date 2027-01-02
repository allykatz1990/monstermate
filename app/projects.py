"""
projects.py: sliced files from your computer, sorted into projects and stages.

  data/projects/<project>/project.json       names, print times, what's printed
  data/projects/<project>/files/<stage>/...  the G-code, in the folders you uploaded
  data/projects/<project>/thumbs/<id>        each file's picture
  data/projects/<project>/bases/<stage>/...  slicer projects (.3mf), to download again later
  data/projects/<project>/models/<stage>/... the parts themselves (.stl), to slice again in Pi Slicer
  data/projects/<project>/docs/<stage>/...   your guides and notes (.md)

A "stage" is a folder: "batch one" in a zip becomes the stage "batch one". Two files
with the same name in different stages are two different files.

The four kinds are told apart by their ending, whichever way they come in. Only G-code
counts as a plate: project.json lists the others under "bases", "models" and "docs", so whatever
reads its "files" (this app, or another one) never takes them for something to print.

Files come in one by one or in a zip. Both are written to the disk as they arrive,
never held in memory, and nothing starts if the disk would get too full.
"""
import asyncio
import datetime
import hashlib
import json
import pathlib
import re
import secrets
import shutil
import threading
import time
import zipfile

from . import config, gcode, threemf

ROOT = config.DATA_DIR / "projects"
TMP = config.DATA_DIR / "tmp"                    # half-finished uploads; emptied on every start
RUNNING = config.DATA_DIR / "running.json"       # {printer: file it is printing}, so a restart loses nothing
ENDINGS = (".gcode", ".gco", ".g")
MOST_DOC = 5_000_000                             # bytes; more text than that would only freeze a phone
MOST_NOTE = 20_000                               # characters
CHUNK = 1 << 20

_lock = threading.RLock()                        # one change at a time: unpacking runs in its own thread
_all: dict[str, dict] = {}                       # project id -> project.json
_running: dict[str, str] = {}
work: dict[str, dict] = {}                       # project id -> {done, total, name, error, added, skipped} while unpacking


class ProjectError(Exception):
    """A problem worth showing as it is."""


# --- loading and saving --------------------------------------------------------------

def start() -> None:
    """Read everything once. Called when the app starts."""
    ROOT.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(TMP, ignore_errors=True)       # uploads cut off by a restart: they are simply sent again
    TMP.mkdir(parents=True)
    _all.clear()
    for f in ROOT.glob("*/project.json"):
        try:
            _all[f.parent.name] = json.loads(f.read_text())
        except (OSError, ValueError) as e:
            print(f"Project {f.parent.name} can't be read: {e}")
    for pid in _all:
        try:
            _own_batches(pid)
        except (OSError, ValueError, KeyError) as e:          # nothing is lost: the list just stays as it was
            print(f"Project {pid}: its STL files couldn't be sorted: {e}")
    _running.clear()
    threading.Thread(target=_learn_parts, daemon=True, name="parts").start()
    try:
        _running.update(json.loads(RUNNING.read_text()))
    except (OSError, ValueError):
        pass


def _write(path: pathlib.Path, data) -> None:
    """Swap in a complete file, so a power cut can't leave half of one."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def _save(pid: str) -> None:
    _write(ROOT / pid / "project.json", _all[pid])


def get(pid: str) -> dict:
    if pid not in _all:
        raise ProjectError("No such project")
    return _all[pid]


def shelf(name: str) -> str | None:
    """Where a file belongs, by its ending: "files" (plates), "bases", "models" or "docs". Also the folder's name."""
    name = name.lower()
    for on, ends in (("files", ENDINGS), ("bases", ".3mf"), ("models", ".stl"), ("docs", (".md", ".markdown"))):
        if name.endswith(ends):
            return on
    return None


def file(pid: str, fid: str, on: str = "files") -> dict:
    f = get(pid).get(on, {}).get(fid)            # projects from before 0.5.0 have no bases or docs
    if not f:
        raise ProjectError("No such file")
    return f


def disk(pid: str, f: dict, on: str = "files") -> pathlib.Path:
    """Where a file is. Stage and name were cleaned before they were stored."""
    return ROOT / pid / on / f["stage"] / f["name"]


def there(pid: str, fid: str, on: str = "files") -> pathlib.Path:
    """The same, for handing it out."""
    path = disk(pid, file(pid, fid, on), on)
    if not path.is_file():
        raise ProjectError("This file is gone from the disk. Add it again.")
    return path


def free_gb() -> float:
    return shutil.disk_usage(config.DATA_DIR).free / 1e9


def room_for(size: int) -> None:
    """Refuse what would leave less than MIN_FREE_GB, the same margin the time lapse keeps."""
    if size / 1e9 > free_gb() - config.MIN_FREE_GB:
        raise ProjectError(f"That needs {size / 1e9:.1f} GB, and only {max(0, free_gb() - config.MIN_FREE_GB):.1f} GB can be used")


# --- names and order ------------------------------------------------------------------------

def _part(text: str) -> str:
    """One folder or file name that is safe on this disk, otherwise as you named it."""
    text = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "", text).strip()
    if len(text.encode()) > 180:                 # disks stop at 255 bytes
        stem, dot, end = text.rpartition(".")
        text = (stem or text).encode()[:170].decode("utf-8", "ignore") + (dot + end if stem and len(end) < 8 else "")
    return text


def split(path: str) -> tuple[str, ...] | None:
    """
    'a\\b/c.gcode' -> ('a', 'b', 'c.gcode'). None for any other kind of file. A path that
    points outside its own folder is refused, and with it the whole upload: no
    slicer or zip program makes one by accident.
    """
    path = path.replace("\\", "/")
    raw = [p for p in path.split("/") if p not in ("", ".")]
    if path.startswith("/") or ".." in (p.strip() for p in raw) or re.match(r"[A-Za-z]:", path):
        raise ProjectError(f"Refused, because this path points outside its folder: {path[:100]}")
    if not raw or not shelf(raw[-1]) or raw[0] == "__MACOSX" or raw[-1].startswith("."):
        return None
    parts = tuple(_part(p) for p in raw)
    return parts if all(p.strip(". ") for p in parts) else None


def unwrap(paths: list[tuple[str, ...]], empty_project: bool) -> int:
    """
    How many outer folders to drop. A single folder around everything ("full/batch
    one/...") is the project itself, not a stage. The exception: one plain folder of
    files added to a project that already has some is a new stage and keeps its name.
    """
    n = 0
    while paths and all(len(p) > n + 1 for p in paths) and len({p[n] for p in paths}) == 1 \
            and (empty_project or any(len(p) > n + 2 for p in paths)):
        n += 1
    return n


def places(paths: list, p: dict) -> list:
    """
    The place of every path in this project, None staying None. The plates decide which
    outer folders go, so a readme lying next to them doesn't change what the stages are called.
    """
    real = [x for x in paths if x]
    lead = next((found for on in ("files", "bases", "models", "docs") if (found := [x for x in real if shelf(x[-1]) == on])), [])
    n = unwrap(lead, not (p["files"] or p.get("bases") or p.get("models")))
    outer = lead[0][:n] if lead else ()
    return [x and (x[n:] if x[:n] == outer and len(x) > n else x) for x in paths]


WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen twenty".split())}


def natural(text: str) -> list:
    """Sort key: batch 0, batch one, batch two, batch three, batch 3.5, batch four, batch 10."""
    out = []
    for bit in re.findall(r"\d+(?:\.\d+)?|[a-z]+|[^a-z\d]+", text.lower()):
        number = float(bit) if bit[0].isdigit() else WORDS.get(bit)
        out.append((0, number, "") if number is not None else (1, 0, bit))
    return out


def title(name: str) -> str:
    """'1229-2114-seat_plate(06)_PETG_0.2_8h59m16s.gcode' -> 'seat_plate(06)': Anycubic's extras taken off."""
    t = re.sub(r"\.\w+$", "", name)
    t = re.sub(r"^\d{4}-\d{4}-", "", t)
    return re.sub(r"_[A-Za-z0-9+-]+_\d+(\.\d+)?_(\d+[dhms])+$", "", t) or name


def shown(f: dict) -> str:
    """What a file is called on the page: your own name for it, else the slicer's."""
    return f.get("label") or title(f["name"])


def doc_title(name: str) -> str:
    """'build-instructions.md' -> 'Build instructions'"""
    t = re.sub(r"[_\s-]+", " ", re.sub(r"\.\w+$", "", name)).strip()
    return t[:1].upper() + t[1:] or name


def base_title(name: str) -> str:
    """Like title(), and a sliced plate saved as 'x.gcode.3mf' loses both endings."""
    return title(re.sub(r"\.gcode(?=\.3mf$)", "", name, flags=re.I))


# --- what the page shows ------------------------------------------------------------------------

def _totals(files) -> dict:
    files = list(files)
    left = [f for f in files if not f["printed"]]
    return {"files": len(files), "printed": len(files) - len(left), "seconds_left": sum(f["seconds"] or 0 for f in left),
            "grams_left": round(sum(f["grams"] or 0 for f in left)), "bytes": sum(f["size"] for f in files)}


def _stages(p: dict) -> list[str]:
    """In your own order where you set one, the rest sorted in after it."""
    have = {f["stage"] for f in p["files"].values()}
    mine = [s for s in p.get("order") or [] if s in have]
    if not mine:
        return sorted(have, key=natural)
    return mine + sorted(have - set(mine), key=natural)


def listing() -> list[dict]:
    with _lock:
        return [{"id": pid, "name": p["name"], "note": p.get("note"), **_totals(p["files"].values()), "work": work.get(pid)}
                for pid, p in sorted(_all.items(), key=lambda x: natural(x[1]["name"]))]


def _dated(f: dict) -> dict:
    """
    added: when this content came in. replaced: it took the place of an older file with this
    name. Files from before 0.13.0 never wrote that down, so the page just calls them uploaded.
    """
    return {**{k: f[k] for k in ("name", "size", "added")}, "replaced": bool(f.get("replaced"))}


def _bases(p: dict) -> list[dict]:
    """The 3MF files, each with the plates it was the source of ("for")."""
    titles = {fid: (title(f["name"]), f.get("label") or "") for fid, f in p["files"].items()}
    out = [{"id": bid, "title": base_title(b["name"]), "folder": b["stage"], **_dated(b),
            "for": threemf.match(base_title(b["name"]), b["stage"], b.get("plates") or [], p["files"], titles)}
           for bid, b in p.get("bases", {}).items()]
    return sorted(out, key=lambda b: (natural(b["folder"]), natural(b["title"])))


def _models(p: dict) -> tuple[list[dict], dict[str, list]]:
    """
    The STL files, each with the plates its part is on ("on"), and for every plate the parts
    it holds: {plate: [{name, count, stls}]}. The link is the name alone: the slicer writes
    the name of each model it put on the plate into the G-code. Several STLs may have one name
    (an old version in another folder), so a part lists all of them, the newest first. Whether
    the shape fits too is checked in the browser (static/shape-worker.js), when it matters.
    """
    named: dict[str, list[str]] = {}
    mine = p.get("models", {})
    for mid in sorted(reversed(mine), key=lambda m: mine[m]["added"], reverse=True):       # of the same second, the last one first
        named.setdefault(threemf.plain(gcode._model(mine[mid]["name"])), []).append(mid)
    plates, on = {}, {mid: [] for mid in mine}
    for fid, f in p["files"].items():
        plates[fid] = [{"name": n, "count": c, "stls": named.get(threemf.plain(n), [])}
                       for n, c in sorted((f.get("parts") or {}).items(), key=lambda x: natural(x[0]))]
        for part in plates[fid]:
            for mid in part["stls"]:
                on[mid].append(fid)
    plan = (p.get("plan") or {}).get("plates") or []
    def batches(mid: str) -> list[str]:          # its folder, or else every batch with a plate it is on. None of those: [""]
        m, plain = mine[mid], threemf.plain(gcode._model(mine[mid]["name"]))
        return [m["stage"]] if m["stage"] else list(dict.fromkeys(p["files"][fid]["stage"] for fid in on[mid])) \
            or list(dict.fromkeys(x["stage"] for x in plan if any(threemf.plain(y["name"]) == plain for y in x["parts"]))) or [""]
    out = [{"id": mid, "title": gcode._model(m["name"]), "folder": m["stage"], "batches": batches(mid), "on": on[mid], **_dated(m)}
           for mid, m in mine.items()]
    return sorted(out, key=lambda m: (natural(m["folder"]), natural(m["title"]))), plates


def _batches(p: dict, models: list[dict]) -> list[str]:
    """The batches the STL files are sorted into: in the order of the plates, then the other folders, and last "", what is in none."""
    have = {b for m in models for b in m["batches"]}
    plates = list(dict.fromkeys(_stages(p) + [x["stage"] for x in (p.get("plan") or {}).get("plates") or []]))
    return [b for b in plates if b in have and b] + sorted(have - set(plates) - {""}, key=natural) + ([""] if "" in have else [])


def _docs(p: dict) -> list[dict]:
    out = [{"id": did, "title": doc_title(d["name"]), "folder": d["stage"], "version": d["md5"][:8], **_dated(d)}
           for did, d in p.get("docs", {}).items()]
    return sorted(out, key=lambda d: (natural(d["folder"]), natural(d["title"])))


def detail(pid: str) -> dict:
    with _lock:
        p = get(pid)
        stages, bases, notes = [], _bases(p), p.get("notes", {})
        models, parts = _models(p)
        for s in _stages(p):
            files = sorted(((fid, f) for fid, f in p["files"].items() if f["stage"] == s), key=lambda x: natural(shown(x[1])))
            stages.append({"name": s, "note": notes.get(s), **_totals(f for _, f in files),
                           "items": [{"id": fid, "title": shown(f), "slicer_title": title(f["name"]), "bases": [b["id"] for b in bases if fid in b["for"]],
                            "parts": parts[fid], **_dated(f), **{k: f.get(k) for k in (
                               "seconds", "grams", "material", "color", "printed", "last", "thumb")}} for fid, f in files]})
        return {"id": pid, "name": p["name"], "note": p.get("note"), **_totals(p["files"].values()), "stages": stages,
                "bases": bases, "models": models, "batches": _batches(p, models), "docs": _docs(p), "plan": p.get("plan"), "work": work.get(pid)}


# --- your changes ---------------------------------------------------------------------------------

def create(name: str) -> str:
    name = str(name or "").strip()[:80]
    if not name:
        raise ProjectError("Give the project a name")
    with _lock:
        base = pid = config.slug(name.lower())
        n = 2
        while pid in _all or (ROOT / pid).exists():
            pid, n = f"{base}-{n}", n + 1
        (ROOT / pid / "files").mkdir(parents=True)
        (ROOT / pid / "thumbs").mkdir()
        _all[pid] = {"name": name, "created": _now(), "order": [], "files": {}, "sorted": True}        # sorted: see _own_batches
        _save(pid)
        return pid


def set_printed(pid: str, fid: str, on: bool) -> None:
    with _lock:
        file(pid, fid)["printed"] = {"at": _now(), "how": "you"} if on else None
        _save(pid)


def set_note(pid: str, stage: str | None, text) -> None:
    """A note on a stage, or on the whole project when stage is None. Empty takes it away."""
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(text) > MOST_NOTE:
        raise ProjectError(f"A note can have {MOST_NOTE:,} characters, and this one has {len(text):,}. Add it as an .md file instead.")
    note = {"text": text, "at": _now()} if text else None
    with _lock:
        p = get(pid)
        if stage is None:
            p["note"] = note
        elif note:
            if stage not in _stages(p):
                raise ProjectError("No such stage")
            p.setdefault("notes", {})[stage] = note
        else:
            p.get("notes", {}).pop(stage, None)
        _save(pid)


# Renaming only changes what a file is called on the page, and on the printer if it was
# never sent there. The file on the disk keeps its name, and so does one the printer
# already knows (remote_name): that name is how its print finds the file again.

MAX_LABEL = 200


def rename(pid: str, fid: str, label) -> None:
    """Your own name for a file. Empty goes back to the slicer's."""
    label = re.sub(r"[\x00-\x1f\x7f]+", " ", str(label or "")).strip()[:MAX_LABEL].strip()
    with _lock:
        f = file(pid, fid)
        by = "parts" if f.get("parts") and label == _from_parts(f) else "you"
        for k in ("label", "label_by"):
            f.pop(k, None)
        if label and label != title(f["name"]):
            f["label"], f["label_by"] = label, by
        _save(pid)


def _from_parts(f: dict) -> str:
    """{'hull_3': 1, 'lid_1': 2} on 'lid_1_plate(11)' -> 'Plate 11: hull_3, lid_1 x2'. '' if no parts are known."""
    names = [f"{k} x{n}" if n > 1 else k for k, n in sorted((f.get("parts") or {}).items(), key=lambda x: natural(x[0]))]
    if not names:
        return ""
    m = re.search(r"plate[ _-]*\(?0*(\d+)\)?", title(f["name"]), re.I)
    start, n = f"Plate {m[1]}: " if m else "", len(names)
    while n > 1 and len(start + ", ".join(names[:n])) > MAX_LABEL - 15:
        n -= 1
    return (start + ", ".join(names[:n]) + (f" and {len(names) - n} more" if n < len(names) else ""))[:MAX_LABEL]


def _know_parts(pid: str, fid: str) -> None:
    """Read which parts are on the plate, once per file. Slow for some files, so call it outside the lock."""
    f = file(pid, fid)
    if f.get("parts") is None:
        try:
            found = gcode.parts(disk(pid, f))
        except OSError:
            raise ProjectError("This file is gone from the disk. Add it again.")
        with _lock:
            now = file(pid, fid)
            if now["md5"] == f["md5"]:           # it may have been replaced meanwhile
                now["parts"] = found
                _save(pid)


def _learn_parts() -> None:
    """Once after an update: read the parts of plates that were added before every plate got them. In a thread of its own."""
    for pid in list(_all):
        for fid, f in list(_all.get(pid, {}).get("files", {}).items()):
            if f.get("parts") is None:
                try:
                    _know_parts(pid, fid)
                except ProjectError:             # deleted meanwhile, or gone from the disk
                    pass
                time.sleep(0.05)                  # a print may be running: no hurry


def suggest(pid: str, fid: str) -> str:
    """A name made from the parts on the plate. Changes nothing."""
    _know_parts(pid, fid)
    name = _from_parts(file(pid, fid))
    if not name:
        raise ProjectError("This file doesn't say which parts are on it. Turn on \"Exclude objects\" in the slicer to have it listed.")
    return name


def name_all(pid: str) -> dict:
    """Name every file after its parts, except the ones you named yourself."""
    out = {"named": 0, "kept": 0, "unknown": 0}
    for fid in list(get(pid)["files"]):
        try:
            if file(pid, fid).get("label_by") == "you":
                out["kept"] += 1
                continue
            _know_parts(pid, fid)
            with _lock:
                f = file(pid, fid)
                name = _from_parts(f)
                if name:
                    f["label"], f["label_by"] = name, "parts"
        except ProjectError:                     # deleted meanwhile, or gone from the disk
            name = ""
        out["named" if name else "unknown"] += 1
    with _lock:
        get(pid)
        _save(pid)
    return out


def move_stage(pid: str, stage: str, by: int) -> None:
    with _lock:
        order = _stages(get(pid))
        if stage not in order:
            raise ProjectError("No such stage")
        i = order.index(stage)
        order.insert(max(0, i + by), order.pop(i))
        _all[pid]["order"] = order
        _save(pid)


def remove(pid: str, fid: str | None, on: str = "files") -> None:
    """Delete one file, or the whole project when no file is given."""
    with _lock:
        if fid is None:
            get(pid)
            if pid in work and not work[pid].get("finished"):
                raise ProjectError("Wait until its zip is unpacked")
            del _all[pid]
            work.pop(pid, None)
            shutil.rmtree(ROOT / pid)
            return
        f = file(pid, fid, on)
        del _all[pid][on][fid]
        _save(pid)
        disk(pid, f, on).unlink(missing_ok=True)
        if on == "files":
            (ROOT / pid / "thumbs" / fid).unlink(missing_ok=True)


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# --- files coming in ----------------------------------------------------------------------------------

def _at(pid: str, stage: str, name: str):
    return next(((fid, f) for fid, f in get(pid).get(shelf(name), {}).items() if (f["stage"], f["name"]) == (stage, name)), (None, None))


def plan(pid: str, sent: list[dict]) -> list[dict]:
    """
    Before a folder is uploaded: where each file goes, and which are here already.
    sent: [{path, size}]. Answers one {path, skip} each, path being the new place or None.
    """
    paths = [split(str(x["path"])) for x in sent]
    with _lock:
        out = []
        for x, p in zip(sent, places(paths, get(pid))):
            old = _at(pid, "/".join(p[:-1]), p[-1])[1] if p else None
            # For big plates and 3MFs the same size means the same file. Not for a guide, where fixing a typo
            # often keeps the size, and not for an STL: a part that was only reshaped has as many triangles as before.
            out.append({"path": "/".join(p) if p else None,
                        "skip": not p or bool(old and old["size"] == int(x["size"]) and shelf(p[-1]) in ("files", "bases"))})
    room_for(sum(int(x["size"]) for x, o in zip(sent, out) if not o["skip"]))
    return out


class Incoming:
    """One file on its way in: write(chunk) as often as needed, then keep() or drop()."""

    def __init__(self, name: str):
        self.path = TMP / secrets.token_hex(8)
        self.out = open(self.path, "wb")
        self.md5, self.tools, self.size = hashlib.md5(), gcode.Tools(), 0
        self.plate = shelf(name) == "files"

    def write(self, chunk: bytes):
        self.out.write(chunk)
        self.md5.update(chunk)
        if self.plate:
            self.tools.feed(chunk)
        self.size += len(chunk)

    def drop(self):
        self.out.close()
        self.path.unlink(missing_ok=True)

    def keep(self, pid: str, parts: tuple[str, ...]) -> str:
        """Move it into the project: "new", "replaced", or "" if exactly this file was there already."""
        self.out.close()
        stage, name, md5 = "/".join(parts[:-1]), parts[-1], self.md5.hexdigest()
        with _lock:
            fid, old = _at(pid, stage, name)
            if old and old["md5"] == md5:
                self.drop()
                return ""
        if not self.plate:
            return self._keep_other(pid, stage, name, md5)
        info, picture = gcode.read(self.path, self.tools.seen)
        on_plate = gcode.parts(self.path)
        with _lock:
            get(pid)                              # it may have been deleted meanwhile
            fid = fid or secrets.token_hex(5)
            # A changed file under an old name was sliced again: it hasn't been printed yet.
            f = {"stage": stage, "name": name, "size": self.size, "md5": md5, "added": _now(), "replaced": bool(old), "printed": None,
                 "last": None, "remote": None, "thumb": bool(picture), "parts": on_plate, **info}
            if old and old.get("label"):         # sliced again: your name stays, one made from the parts is made anew
                f["label"], f["label_by"] = old["label"], old["label_by"]
                if old["label_by"] == "parts":
                    if _from_parts(f):
                        f["label"] = _from_parts(f)
                    else:
                        del f["label"], f["label_by"]
            to = disk(pid, f)
            to.parent.mkdir(parents=True, exist_ok=True)
            self.path.replace(to)
            if picture:
                (ROOT / pid / "thumbs" / fid).write_bytes(picture)
            _all[pid]["files"][fid] = f
            _save(pid)
        return "replaced" if old else "new"

    def _keep_other(self, pid: str, stage: str, name: str, md5: str) -> str:
        """A 3MF, an STL or an .md file. A newer one under the same name takes the old one's place."""
        on = shelf(name)
        f = {"stage": stage, "name": name, "size": self.size, "md5": md5, "added": _now()}
        if on == "bases":
            f["plates"] = threemf.read(self.path)
        elif self.size > MOST_DOC:
            raise ProjectError(f"{name} is over {MOST_DOC // 1_000_000} MB, too much to show as a page")
        with _lock:
            p = get(pid)
            old = _at(pid, stage, name)[0]
            fid, f["replaced"] = old or secrets.token_hex(5), bool(old)
            to = disk(pid, f, on)
            to.parent.mkdir(parents=True, exist_ok=True)
            self.path.replace(to)
            p.setdefault(on, {})[fid] = f
            _save(pid)
        return "replaced" if old else "new"


async def receive(stream, pid: str, path: str, size: int) -> str:
    """One file, straight from the browser to the disk. Answers what became of it, like Incoming.keep."""
    parts = split(path)
    if not parts:
        raise ProjectError("Only G-code, 3MF, STL and .md files can be added")
    get(pid)
    room_for(size)
    inc = Incoming(parts[-1])
    try:
        async for chunk in stream:
            inc.write(chunk)
        if inc.size != size:
            raise ProjectError("The upload was cut off. Add it again.")
        return await asyncio.to_thread(inc.keep, pid, parts)
    except BaseException:
        inc.drop()
        raise


async def receive_zip(stream, pid: str, size: int, name: str = "") -> None:
    """Save the zip, then unpack it in the background. work[pid] tells how far it is. name: what the zip is called."""
    get(pid)
    if pid in work and not work[pid].get("finished"):
        raise ProjectError("Another zip is still being unpacked")
    room_for(size)
    path = TMP / (secrets.token_hex(8) + ".zip")
    try:
        got = 0
        with open(path, "wb") as f:
            async for chunk in stream:
                f.write(chunk)
                got += len(chunk)
        if got != size:
            raise ProjectError("The upload was cut off. Add it again.")
        names, shared = await asyncio.to_thread(_look_into, path, pid, name)
        if shared:
            _adopt(pid, shared)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    work[pid] = {"done": 0, "total": len(names), "name": "", "added": 0, "replaced": 0, "skipped": 0, "error": "", "finished": False}
    task = asyncio.create_task(asyncio.to_thread(_unpack, path, pid, names))
    _tasks.add(task)                              # keeps the task alive; Python only holds tasks weakly
    task.add_done_callback(_tasks.discard)


_tasks: set = set()


def _own_batch(paths: list[tuple[str, ...]], called: str, p: dict) -> list[tuple[str, ...]]:
    """
    Loose files in a zip that is added to a project with files: they become a batch of their
    own, named after the zip, instead of mixing with what is there. Unless most of them are
    there already, loose too: then it's a newer version of those, and takes their place.
    """
    loose = [x[-1].lower() for x in paths if len(x) == 1 and shelf(x[-1]) != "docs"]
    called = re.sub(r"(?i)(\s*\(\d+\))?\.zip$", "", called.strip())                            # "Shore station (1).zip", as a browser names a second download
    there_ = {f["name"].lower() for on in ("files", "bases", "models") for f in p.get(on, {}).values() if not f["stage"]}
    if not loose or not any(p.get(on) for on in ("files", "bases", "models")) or 2 * sum(n in there_ for n in loose) >= len(loose):
        return paths
    batch = _part(re.sub(r"[/\\]", " ", called)[:80]).strip(". ")
    return [(batch, *x) if len(x) == 1 and batch else x for x in paths]


def _own_batches(pid: str) -> None:
    """
    Once, after the update that sorts STL files by batch: the files of a zip that was added
    before it lie loose among the others. They get their own batch too, if it is clear that
    they belong together: added in one go, later than the first ones, none of them on a plate
    here, and with exactly one guide, which gives the batch its name.
    """
    p = _all[pid]
    if p.get("sorted"):
        return
    when = lambda f: datetime.datetime.fromisoformat(f["added"]).timestamp()                      # noqa: E731
    on = {m["id"]: m["on"] for m in _models(p)[0]}
    goes, docs = [], [(did, d) for did, d in p.get("docs", {}).items() if not d["stage"]]
    for mid, m in sorted(((i, m) for i, m in p.get("models", {}).items() if not m["stage"]), key=lambda x: when(x[1])):
        if goes and when(m) - when(goes[-1][-1][1]) < 120:
            goes[-1].append((mid, m))
        else:
            goes.append([(mid, m)])
    moved = []
    for go in goes[1:]:
        with_it = [(did, d) for did, d in docs if when(go[0][1]) - 120 < when(d) < when(go[-1][1]) + 120]
        name = _part(re.sub(r"(?i)[\s_-]*\b(guide|instructions|notes|read ?me)\b[\s_-]*$", "", doc_title(with_it[0][1]["name"]))).strip(". ") if len(with_it) == 1 else ""
        if name and not any(on[mid] for mid, _ in go) and name not in {f["stage"] for k in ("files", "models", "docs") for f in p.get(k, {}).values()}:
            moved += [("models", f, name) for _, f in go] + [("docs", with_it[0][1], name)]
    old = []
    for kind, f, name in moved:                  # copy, write it down, and only then drop the old one: a power cut costs nothing
        was, to = disk(pid, f, kind), disk(pid, {**f, "stage": name}, kind)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(was, to)
        old.append(was)
    for _, f, name in moved:
        f["stage"] = name
    p["sorted"] = True
    _save(pid)
    for was in old:
        was.unlink(missing_ok=True)


def _look_into(path: pathlib.Path, pid: str, called: str = "") -> tuple[list[tuple[str, tuple[str, ...]]], dict | None]:
    """Check the whole zip before anything is unpacked: paths, contents and space. Also its list, if it's a shared project."""
    from . import share                          # here, because share.py needs this file first
    try:
        with zipfile.ZipFile(path) as z:
            shared = share.read_list(z)
            infos = [(i, split(i.filename)) for i in z.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError, ValueError):
        raise ProjectError("That isn't a zip file, or it's damaged")
    infos = [(i, p) for i, p in infos if p and not (shelf(p[-1]) == "docs" and i.file_size > MOST_DOC)]
    if not infos:
        raise ProjectError("There are no G-code, 3MF, STL or .md files in that zip")
    if any(i.flag_bits & 1 for i, _ in infos):
        raise ProjectError("That zip has a password. Make one without.")
    room_for(sum(i.file_size for i, _ in infos))
    if shared:
        return [(i.filename, share.place(p)) for i, p in infos], shared
    p = get(pid)
    return [(i.filename, x) for (i, _), x in zip(infos, _own_batch(places([x for _, x in infos], p), called, p))], None


def _adopt(pid: str, shared: dict) -> None:
    """What came with a shared project besides its files: its name, its note and its list of plates."""
    with _lock:
        p = get(pid)
        if shared["name"] and not any(p.get(on) for on in ("files", "bases", "models", "docs")):      # a new one, named after the zip so far
            p["name"] = shared["name"]
        if shared["note"] and not p.get("note"):
            p["note"] = {"text": shared["note"], "at": _now()}
        if shared["plates"]:
            p["plan"] = {"plates": shared["plates"], "notes": shared["notes"]}
        _save(pid)


def _unpack(path: pathlib.Path, pid: str, names: list) -> None:
    """In a thread. Python reads no more of an entry than the size checked above, so a rigged zip can't fill the disk."""
    w = work[pid]
    try:
        with zipfile.ZipFile(path) as z:
            for name, parts in names:
                w["name"] = title(parts[-1])
                inc = Incoming(parts[-1])
                try:
                    with z.open(name) as src:
                        while chunk := src.read(CHUNK):
                            inc.write(chunk)
                            time.sleep(0.001)     # leaves the camera and the time lapse their turn
                    w[{"new": "added", "replaced": "replaced", "": "skipped"}[inc.keep(pid, parts)]] += 1
                except BaseException:
                    inc.drop()
                    raise
                w["done"] += 1
    except NotImplementedError:                   # Windows packs files over 2 GB in a way Python can't read
        w["error"] = "This zip uses a packing method that can't be read here. Use \"Add a folder\" instead."
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, ValueError, ProjectError) as e:
        w["error"] = f"Stopped at {w['name']}: {e}. The files before it are here; add the zip again for the rest."
    finally:
        path.unlink(missing_ok=True)
        w["finished"] = True


# --- and out again ---------------------------------------------------------------------------------------

class _Pipe:
    """What zipfile writes, kept only until it has gone to the browser."""

    def __init__(self):
        self.parts = []

    def write(self, data) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self):
        pass

    def take(self) -> bytes:
        out, self.parts = b"".join(self.parts), []
        return out


def all_zip(pid: str, on: str):
    """
    Every 3MF or STL of a project in one zip, in its folders, made while it is being sent:
    no second copy on the disk, and little work for the Pi, because nothing is packed again.
    """
    with _lock:
        todo = [(f"{b['stage']}/{b['name']}".lstrip("/"), disk(pid, b, on)) for b in get(pid).get(on, {}).values()]
    if not todo:
        raise ProjectError("There are no files to download")
    return _zip(todo)


def _zip(todo: list):
    pipe = _Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED) as z:
        for name, path in todo:
            if not path.is_file():                # deleted meanwhile
                continue
            info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
            with open(path, "rb") as src, z.open(info, "w") as out:
                while chunk := src.read(CHUNK):
                    out.write(chunk)
                    yield pipe.take()
    yield pipe.take()


def to_slice(pid: str, wanted: list[dict]) -> tuple[list[tuple[str, pathlib.Path]], list[dict]]:
    """[{id, as_is, mirrored}] -> the STL files with their names, and how many of each. Parts set to 0 stay home."""
    files, counts = [], []
    for w in wanted:
        n, m = (max(0, min(int(w.get(k) or 0), 50)) for k in ("as_is", "mirrored"))
        if n + m:
            path = there(pid, str(w.get("id")), "models")
            files.append((path.stem + ".stl", path))
            counts.append({"as_is": n, "mirrored": m})
    if not files:
        raise ProjectError("Set at least one part to 1 or more")
    return files, counts


# --- which file is on which printer ---------------------------------------------------------------------

def remote_name(pid: str, fid: str) -> str:
    """
    The name a file gets on the printer: its stage and its name on the page, in plain letters. It's
    unique over all projects, because that name is how a finished print finds its
    file again (follow), and so equal names in two stages don't overwrite each other.
    """
    with _lock:
        f = file(pid, fid)
        if not f.get("remote"):
            taken = {x.get("remote") for p in _all.values() for x in p["files"].values()}
            stem = config.slug("_".join(x for x in (f["stage"].replace("/", "_"), shown(f)) if x), 80)
            name, n = f"{stem}.gcode", 2
            while name in taken:
                name, n = f"{stem}-{n}.gcode", n + 1
            f["remote"] = name
            _save(pid)
        return f["remote"]


def remember(pid: str, fid: str, sets: dict, nozzle: int | None) -> None:
    """
    For slicing it again: the settings a batch gave each part of this plate, {part: {walls, infill_pct, supports}},
    and the nozzle temperature that was picked for it (None: it was left to the filament profile).
    """
    with _lock:
        file(pid, fid).update(sets=sets, nozzle=nozzle)
        _save(pid)


def printing(pid: str, fid: str) -> bool:
    """Is a printer busy with this plate? Its check mark needs the entry as it is, so nothing may replace it until then."""
    return file(pid, fid).get("remote") in _running.values()


def follow(printer_id: str, st: dict) -> None:
    """
    Called with every state a printer reports. A file is checked off only when the
    printer was seen printing it and then says "complete". Cancelled and failed
    prints leave it open, and so does anything unclear.
    """
    if not st.get("online") or not st.get("ready"):
        return                                    # no answer is no ending
    name = pathlib.PurePosixPath(st.get("file") or "").name
    run = _running.get(printer_id)
    if st["state"] in ("printing", "paused"):
        if name and name != run:
            _running[printer_id] = name
            _write(RUNNING, _running)
        return
    if not run:
        return
    del _running[printer_id]
    _write(RUNNING, _running)
    if name not in ("", run):
        return
    with _lock:
        for pid, p in _all.items():
            for f in p["files"].values():
                if f.get("remote") == run:
                    if st["state"] == "complete":
                        f["printed"], f["last"] = {"at": _now(), "how": "printer"}, None
                    elif st["state"] in ("cancelled", "error"):
                        f["last"] = {"at": _now(), "result": "cancelled" if st["state"] == "cancelled" else "failed"}
                    _save(pid)
