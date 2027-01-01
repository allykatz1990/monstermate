"""
share.py: a project for someone else, as one zip, and such a zip coming in.

What goes along: the STL files, the slicer's 3MF files, the list of plates with the parts on
them, and the guides and notes you tick. Someone with another printer opens the zip in their
own MonsterMate, picks their printer and profiles, and slices all of it as a batch.

What never does: sliced files, time lapses, what is printed, and every setting of this app
(printers, addresses, passwords). They aren't even looked at here. A 3MF file goes as a copy
without the G-code, addresses and names some slicers save in it (threemf.clean).

Guides and notes were written for yourself, so they start unticked, and the page says when one
has an address or a phone number in it. Words you put on the project's list are a lock: nothing
that has one of them in its name or its text can go out.

A zip that comes in is somebody else's data: everything read from it is checked and cut to size.
"""
import json
import pathlib
import re
import secrets
import tempfile
import time
import zipfile

from . import config, projects, threemf

LIST = "monstermate.json"
_SLICED = re.compile(r"\.gcode\.3mf$", re.I)              # a sliced plate in a 3MF's clothes
FOLDERS = {"models": "STL files", "bases": "3MF files", "docs": "Guides"}
_HINTS = (("an e-mail address", r"[\w.+-]+@[\w-]+\.[a-z]{2,}"), ("a network address", r"\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b|\b[\w-]+\.(?:local|lan|home|ts\.net)\b"),
          ("a phone number", r"(?<![\d.])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\.?\d)"), ("a street or post box", r"\bP\.?O\.? ?Box \d+|\b\d{2,5} (?:[A-Z][a-z]+ ){1,3}(?:St|Street|Rd|Road|Ave|Avenue|Dr|Drive|Ln|Lane|Blvd|Hwy)\b"),
          ("a password or key", r"(?i)\b(?:password|passwort|passcode|api[ _-]?key|token)\b\s*[:=]"), ("a folder on your computer", r"[A-Za-z]:\\Users\\|/home/\w+|/Users/\w+"))
README = """This is a project from MonsterMate (https://github.com/allykatz1990/monstermate).

To print it on your own printer:
1. In MonsterMate, open Projects and press "Add a zip". Pick this file as it is.
2. Under "STL files" press "Slice a batch", pick your printer and your profiles, and check the parts.

Without MonsterMate: unpack it. The folders hold the STL files, the slicer's 3MF files and the guides.
There are no sliced files in here, because those only fit the printer they were made for.
"""
_ready: dict[str, tuple[float, str, dict]] = {}          # a word for the download -> (when, project, what goes in)


def _locked(text: str, words: list[str]) -> str | None:
    """The word on your list that is in this text. Case, and _ or - for a space, make no difference."""
    flat = lambda t: re.sub(r"[\s_-]+", " ", t).casefold()      # noqa: E731
    low = flat(text)
    return next((w for w in words if flat(w).strip() and flat(w).strip() in low), None)


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text("utf-8", "replace")
    except OSError:
        return ""


def _head(path: pathlib.Path) -> str:
    """The text an STL may begin with: some programs write a name or a path there."""
    try:
        with open(path, "rb") as f:
            return f.read(300).decode("latin-1")
    except OSError:
        return ""


def _word(pid: str, on: str, x: dict, p: dict, words: list[str]) -> str | None:
    """The word of your list in an STL's or a 3MF's name or inside it."""
    if not words:
        return None
    path = projects.disk(pid, p[on][x["id"]], on)
    try:
        inside = _head(path) if on == "models" else threemf.words(str(path), path.stat().st_mtime)
    except OSError:
        inside = ""
    return _locked(f"{x['folder']} {x['name']}\n{inside}", words)


def look(pid: str) -> dict:
    """Everything that could go along, for the page to tick."""
    d, p = projects.detail(pid), projects.get(pid)
    words = p.get("keep_in") or []

    def row(key, title, text, **more):
        return {"id": key, "title": title, "word": _locked(f"{title}\n{text}", words), "hints": [what for what, find in _HINTS if re.search(find, text)], **more}
    docs = [row(x["id"], x["title"], f"{x['name']} {x['folder']}\n" + _read(projects.disk(pid, p["docs"][x["id"]], "docs")), folder=x["folder"]) for x in d["docs"]]
    notes = [row("*", "Note on the project", d["note"]["text"])] if d["note"] else []
    notes += [row("/" + s["name"], f"Note on {s['name'] or 'the files without a stage'}", s["note"]["text"]) for s in d["stages"] if s["note"]]
    files = {on: [{"title": x["title"], "size": x["size"], "word": _word(pid, on, x, p, words)} for x in d[on] if not _SLICED.search(x["name"])] for on in ("models", "bases")}
    plates = [_locked(json.dumps([s["name"], i["title"], i["material"], i["parts"]], ensure_ascii=False), words) for s in d["stages"] for i in s["items"]]
    return {"words": words, "name": _locked(d["name"], words), "docs": docs, "notes": notes, "plates": plates.count(None), "plates_kept": len(plates) - plates.count(None),
            **{on: {"count": sum(not x["word"] for x in files[on]), "bytes": sum(x["size"] for x in files[on] if not x["word"]),
                    "kept": [{"title": x["title"], "word": x["word"]} for x in files[on] if x["word"]]} for on in files}}


def set_words(pid: str, words) -> None:
    """The project's list of words that never go out. It stays here: the list itself isn't shared either."""
    clean = list(dict.fromkeys(str(w).strip()[:80] for w in words if str(w).strip()))[:50] if isinstance(words, list) else []
    with projects._lock:
        projects.get(pid)["keep_in"] = clean
        projects._save(pid)


def prepare(pid: str, pick: dict) -> str:
    """Remember what was ticked and answer a word to download it with: a browser saves a big file best from a plain link."""
    projects.get(pid)
    ids = lambda k: {str(x) for x in pick.get(k) or []}        # noqa: E731
    want = {"models": pick.get("models") is True, "bases": pick.get("bases") is True, "plates": pick.get("plates") is True, "docs": ids("docs"), "notes": ids("notes")}
    if not any(want.values()):
        raise projects.ProjectError("Tick something to share first")
    for k in [k for k, (when, *_) in _ready.items() if time.time() - when > 3600]:
        del _ready[k]
    key = secrets.token_urlsafe(16)
    _ready[key] = (time.time(), pid, want)
    return key


def ready(key: str) -> tuple[str, dict]:
    if key not in _ready:
        raise projects.ProjectError("This download is too old. Make it again.")
    return _ready[key][1:]


def _plates(pid: str) -> list[dict]:
    """Every plate with its parts, and how many of them were mirrored where the plate's 3MF says so."""
    d, p, known = projects.detail(pid), projects.get(pid), {}
    for b in d["bases"]:
        found = threemf.pieces(projects.disk(pid, p["bases"][b["id"]], "bases")) if b["for"] else []
        alike: dict[str, list[str]] = {}         # the same parts -> the plates that hold exactly those
        for s in d["stages"]:
            for i in s["items"]:
                if i["id"] in b["for"]:
                    have = {threemf.plain(k): n for k, n in (p["files"][i["id"]].get("parts") or {}).items()}
                    alike.setdefault(json.dumps(have, sort_keys=True), []).append(i["id"])
        for have, fids in alike.items():
            same = [x for x in found if {threemf.plain(k): a + m for k, (a, m) in x.items()} == json.loads(have)]
            # Twins that differ, like a left and a right one, can't be told apart by their names. With as many
            # of them here as in the 3MF they're handed out in order: which is which may be off, the total isn't.
            if same and (len(same) == len(fids) or all(x == same[0] for x in same)):
                for n, fid in enumerate(fids):
                    known[fid] = {threemf.plain(k): m for k, (_, m) in same[min(n, len(same) - 1)].items()}
    out = []
    for s in d["stages"]:
        for i in s["items"]:
            parts = [{"name": x["name"], "count": x["count"], "mirrored": known.get(i["id"], {}).get(threemf.plain(x["name"]))} for x in i["parts"]]
            out.append({"stage": s["name"], "title": i["title"], "material": i["material"] or "", "parts": parts})
    return out


def pack(pid: str, want: dict):
    """The zip, made while it is being sent. What is locked by one of your words is left out, whatever the page asked for."""
    d, p = projects.detail(pid), projects.get(pid)
    words, seen = p.get("keep_in") or [], look(pid)
    if seen["name"]:
        raise projects.ProjectError(f"The project's name has \"{seen['name']}\" in it, which is on your list of words")
    ok = {x["id"] for x in seen["docs"] if not x["word"]} & want["docs"]
    notes = {x["id"] for x in seen["notes"] if not x["word"]} & want["notes"]
    plates = [x for x in _plates(pid) if not _locked(json.dumps(x, ensure_ascii=False), words)] if want["plates"] else []
    out = {"monstermate": 1, "name": d["name"], "note": d["note"]["text"] if d["note"] and "*" in notes else "",
           "notes": {s["name"]: s["note"]["text"] for s in d["stages"] if s["note"] and "/" + s["name"] in notes}, "plates": plates}
    pipe = projects._Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED) as z:
        z.writestr("READ ME FIRST.txt", README)
        z.writestr(LIST, json.dumps(out, indent=1, ensure_ascii=False))
        yield pipe.take()
        for on in ("docs", "models", "bases"):
            if not want[on]:
                continue
            for x in d[on]:
                f, name = p[on][x["id"]], "/".join(t for t in (FOLDERS[on], x["folder"], x["name"]) if t)
                path = projects.disk(pid, f, on)
                if not path.is_file() or _locked(name, words) or (on == "docs" and x["id"] not in ok) or (on != "docs" and _word(pid, on, x, p, words)):
                    continue
                if on == "bases":
                    if _SLICED.search(x["name"]):
                        continue
                    with tempfile.NamedTemporaryFile(dir=projects.TMP) as tmp:
                        try:
                            text = threemf.clean(path, tmp)
                        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError):
                            continue                                            # what can't be looked into doesn't go out
                        tmp.flush()
                        if not _locked(text, words):
                            yield from _add(z, pipe, name, pathlib.Path(tmp.name))
                else:
                    yield from _add(z, pipe, name, path, on == "models")
    yield pipe.take()


def _add(z: zipfile.ZipFile, pipe, name: str, path: pathlib.Path, stl: bool = False):
    with open(path, "rb") as src, z.open(zipfile.ZipInfo(name), "w", force_zip64=True) as out:
        if stl:                                  # the first line is free text: some programs write who made it, or where it was
            head = src.read(84)
            if path.stat().st_size == 84 + 50 * int.from_bytes(head[80:84], "little"):
                out.write(b"MonsterMate".ljust(80) + head[80:])
            else:
                src.seek(0)
                src.readline(10_000)
                out.write(b"solid part\n")
        while chunk := src.read(projects.CHUNK):
            out.write(chunk)
            yield pipe.take()


# --- coming in --------------------------------------------------------------------------------------

def read_list(z: zipfile.ZipFile) -> dict | None:
    """The list in a shared zip, checked. None when it's any other zip."""
    try:
        i = next(i for i in z.infolist() if re.fullmatch(rf"(?:[^/]+/)?{re.escape(LIST)}", i.filename))     # in a folder, if it was unpacked and zipped again
        if i.file_size > 5_000_000:
            return None
        raw = json.loads(z.read(i))
        if not isinstance(raw, dict) or raw.get("monstermate") != 1:
            return None
    except (StopIteration, ValueError, RuntimeError):
        return None
    word = lambda v, n: re.sub(r"[\x00-\x1f\x7f]", " ", v)[:n].strip() if isinstance(v, str) else ""       # noqa: E731
    text = lambda v: v[:projects.MOST_NOTE].strip() if isinstance(v, str) else ""                          # noqa: E731
    whole = lambda v, low: v if type(v) is int and low <= v <= 500 else None                                # noqa: E731
    items = lambda v, n: [x for x in v if isinstance(x, dict)][:n] if isinstance(v, list) else []           # noqa: E731
    plates = []
    for x in items(raw.get("plates"), 2000):
        parts = [{"name": word(y.get("name"), 200), "count": whole(y.get("count"), 1), "mirrored": whole(y.get("mirrored"), 0)} for y in items(x.get("parts"), 200)]
        parts = [{**y, "mirrored": y["mirrored"] if y["mirrored"] is None or y["mirrored"] <= y["count"] else None} for y in parts if y["name"] and y["count"]]
        plates.append({"stage": word(x.get("stage"), 200), "title": word(x.get("title"), 200), "material": word(x.get("material"), 40), "parts": parts})
    notes = raw.get("notes") if isinstance(raw.get("notes"), dict) else {}
    return {"name": word(raw.get("name"), 80), "note": text(raw.get("note")), "notes": {word(k, 200): text(v) for k, v in list(notes.items())[:500] if text(v)}, "plates": plates}


def place(parts: tuple[str, ...]) -> tuple[str, ...]:
    """Where a file of a shared zip goes: its own folder, without the one that says what kind it is."""
    at = next((n for n in (0, 1) if len(parts) > n + 1 and parts[n] in FOLDERS.values()), None)
    return parts if at is None else parts[at + 1:]


def needed(pid: str) -> dict[str, tuple[int, int | None, str]]:
    """For a project that came in: {plain part name: (how many as they are, how many mirrored or None if unknown, the material)}."""
    out: dict[str, list] = {}
    for x in (projects.get(pid).get("plan") or {}).get("plates") or []:
        for y in x["parts"]:
            have = out.setdefault(threemf.plain(y["name"]), [0, 0, set()])
            have[2].add(x["material"].upper())
            have[0] += y["count"]
            have[1] = None if y["mirrored"] is None or have[1] is None else have[1] + y["mirrored"]
    return {k: (n if m is None else n - m, m, of.pop() if len(of) == 1 else "") for k, (n, m, of) in out.items()}
