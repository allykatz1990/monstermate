"""
threemf.py: slicer projects (.3mf), and which plate each one belongs to.

A .3mf is a zip. Orca-family slicers (Anycubic Slicer Next, OrcaSlicer, Bambu Studio)
keep small text files in it that say which models stand on which plate. Only those are
read. The models themselves stay packed: nobody needs them here, and they are big.
"""
import functools
import html
import json
import pathlib
import re
import zipfile

from . import gcode

SETTINGS, SLICED = "Metadata/model_settings.config", "Metadata/slice_info.config"
MOST = 5_000_000                                 # bytes of text to read; a file with more is left alone


# --- reading ------------------------------------------------------------------------

def _text(z: zipfile.ZipFile, name: str) -> str:
    try:
        with z.open(name) as f:                  # read(n) stops there, whatever the zip claims
            raw = f.read(MOST + 1)
    except KeyError:
        return ""
    return raw.decode("utf-8", "replace") if len(raw) <= MOST else ""


def _values(xml: str, key: str) -> list[str]:
    return [html.unescape(v) for v in re.findall(rf'<metadata key="{key}" value="([^"]*)"', xml)]


def _count(names) -> dict[str, int]:
    out: dict[str, int] = {}
    for n in map(gcode._model, names):
        if n:
            out[n] = out.get(n, 0) + 1
    return out


def read(path: pathlib.Path) -> list[dict[str, int]]:
    """[{model: how many}] for each plate. Empty if the file doesn't say; that is never an error."""
    try:
        with zipfile.ZipFile(path) as z:
            settings, sliced = _text(z, SETTINGS), _text(z, SLICED)
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError):
        return []
    names = {}                                   # object number -> model name
    for number, body in re.findall(r'<object id="(\d+)"[^>]*>(.*?)</object>', settings, re.S):
        names[number] = (_values(body, "name") or [""])[0]
    plates = [_count(names.get(n, "") for n in _values(body, "object_id"))
              for body in re.findall(r"<plate>(.*?)</plate>", settings, re.S)]
    if not any(plates):                          # a "sliced plate" export lists its models in the other file
        plates = [_count(html.unescape(n) for n in re.findall(r'<object [^>]*name="([^"]*)"', body))
                  for body in re.findall(r"<plate>(.*?)</plate>", sliced, re.S)]
    return [p for p in plates if p]


# --- which plate it belongs to -------------------------------------------------------

_PLATE = re.compile(r"plate[ _-]*\(?0*(\d+)\)?", re.I)
# Folder names that only say "the 3MF files are in here"
_CARRIER = {"3mf", "3mfs", "project", "projects", "base", "bases", "file", "files", "slicer"}
_WORDS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}


@functools.lru_cache(4096)
def _key(title: str) -> tuple[str, tuple[str, ...]]:
    """'lid_1_plate(02)' -> ('2', ('lid', '1')): the plate's number, and the other words."""
    m = _PLATE.search(title)
    rest = title[:m.start()] + " " + title[m.end():] if m else title
    return (m[1] if m else "", tuple(_WORDS.get(w, w) for w in re.findall(r"[a-z]+|\d+", re.sub(r"\b3mf\b", " ", rest.lower()))))


@functools.lru_cache(1024)
def _folders(stage: str) -> tuple:
    return tuple(_key(s) for s in stage.split("/") if not set(re.findall(r"[a-z0-9]+", s.lower())) <= _CARRIER)


def _near(a: str, b: str) -> bool:
    """The same folder, or one inside the other. "batch one" and "Batch 1" are the same."""
    x, y = _folders(a), _folders(b)
    n = min(len(x), len(y))
    return x == y or (n > 0 and x[:n] == y[:n])


def plain(name: str) -> str:
    """A model's name the way it can be compared: some slicers turn spaces and dots into underscores."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _same_parts(a: dict, b: dict) -> bool:
    flat = lambda d: sorted((plain(k), n) for k, n in d.items())
    return bool(a) and bool(b) and flat(a) == flat(b)


def match(base_title: str, stage: str, plates: list[dict], files: dict[str, dict], titles: dict[str, tuple]) -> list[str]:
    """
    The plates this 3MF was the source of, as file ids. Only what is clear: when two
    plates fit equally well, none is picked and the 3MF is just listed by itself.

    files: {id: {stage, parts}}, titles: {id: (the slicer's name, your own name)}
    """
    number, rest = _key(base_title)
    every = list(files)

    def only(found: list[str], parts: dict) -> str | None:
        """One of several: the one with the same parts, or else the one with the same number."""
        for sieve in (lambda i: _same_parts(files[i].get("parts") or {}, parts),
                      lambda i: number and any(_key(t)[0] == number for t in titles[i])):
            if len(found) > 1:
                found = [i for i in found if sieve(i)] or found
        return found[0] if len(found) == 1 else None

    def by_name(pool, parts):
        return only([i for i in pool if any(_key(t) == (number, rest) for t in titles[i])], parts)

    def by_parts(pool, parts):
        return only([i for i in pool if _same_parts(files[i].get("parts") or {}, parts)], parts)

    def by_number(pool, parts):
        """'plate 11.3mf': a number, and no word that speaks against the plate that has it."""
        def fits(i):
            known = set(_CARRIER).union(*(_key(t)[1] for t in (*titles[i], *files[i]["stage"].split("/"))))
            other = files[i].get("parts") or {}
            return number in {_key(t)[0] for t in titles[i]} and set(rest) <= known and not (other and parts and not _same_parts(other, parts))
        return only([i for i in pool if fits(i)], parts) if number else None

    pools = ([i for i in every if _near(files[i]["stage"], stage)], every)
    if len(plates) > 1:                          # one 3MF with a whole batch in it: every plate finds its own
        out = []
        for parts in plates:
            # Twins, like a left and a right side on a plate each, look alike here. Which is which
            # doesn't matter when this file has as many of them as there are: all are from it.
            alike = sum(_same_parts(parts, other) for other in plates)
            found = next((f for pool in pools if (f := [i for i in pool if _same_parts(files[i].get("parts") or {}, parts)])), [])
            if len(found) > alike:
                found = [h for h in (by_parts(found, parts),) if h]
            out += [i for i in found if i not in out]
        if out:
            return out
    parts = plates[0] if len(plates) == 1 else {}
    for pool in pools:
        for way in (by_name, by_parts, by_number):
            if hit := way(pool, parts):
                return [hit]
    return []


# --- left and right -----------------------------------------------------------------------

def _flips(transform: str) -> bool:
    """Does this turn a left part into a right one? Then the determinant of its matrix is below zero."""
    try:
        a, b, c, d, e, f, g, h, i = map(float, transform.split()[:9])
    except ValueError:
        return False
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) < 0


def pieces(path: pathlib.Path) -> list[dict[str, list[int]]]:
    """See _pieces. A 3MF is read once: the batch screen asks for the same ones again and again."""
    try:
        return _pieces(str(path), path.stat().st_mtime)
    except OSError:
        return []


@functools.lru_cache(maxsize=200)
def _pieces(path: str, _changed: float) -> list[dict[str, list[int]]]:
    """
    Like read(), with the mirrored ones apart: [{model: [as it is, mirrored]}] for each plate.
    Empty if the file doesn't say. The G-code gives a mirrored part the same name, so a
    slicer's project is the one place where this is written down.
    """
    try:
        with zipfile.ZipFile(path) as z:
            settings, model = _text(z, SETTINGS), _text(z, "3D/3dmodel.model")
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError):
        return []
    names = {n: (_values(body, "name") or [""])[0] for n, body in re.findall(r'<object id="(\d+)"[^>]*>(.*?)</object>', settings, re.S)}
    inside = {}                                  # object number -> is the model in it flipped
    for number, body in re.findall(r'<object id="(\d+)"[^>]*>(.*?)</object>', model, re.S):
        if m := re.search(r'<component [^>]*transform="([^"]*)"', body):
            inside[number] = _flips(m[1])
    placed: dict[str, list[bool]] = {}           # object number -> one entry for each time it was placed
    for tag in re.findall(r"<item [^>]*>", model):
        if m := re.search(r'objectid="(\d+)"', tag):
            t = re.search(r'transform="([^"]*)"', tag)
            placed.setdefault(m[1], []).append(_flips(t[1] if t else "") != inside.get(m[1], False))
    out = []
    for body in re.findall(r"<plate>(.*?)</plate>", settings, re.S):
        plate: dict[str, list[int]] = {}
        for one in re.findall(r"<model_instance>(.*?)</model_instance>", body, re.S):
            number, nth = (_values(one, "object_id") or [""])[0], (_values(one, "instance_id") or ["0"])[0]
            name = gcode._model(names.get(number, ""))
            if not name or not nth.isdigit() or int(nth) >= len(placed.get(number, [])):
                return []                        # not written the way we know: better no answer than a wrong one
            plate.setdefault(name, [0, 0])[placed[number][int(nth)]] += 1
        if plate:
            out.append(plate)
    return out


# --- a copy for someone else ----------------------------------------------------------------

# What stays out of it: sliced G-code and what it was sliced for, pictures and files someone attached
_OUT = re.compile(r"\.gcode(\.md5)?$|^Metadata/slice_info\.config$|^Metadata/_rels/model_settings\.config\.rels$|^Auxiliaries/", re.I)
# Settings that say where a printer is, or who someone is
_MINE = re.compile(r"host|api_?key|password|passcode|access_code|serial|user(_?name|_?id)?$|e_?mail|_ip$|^ip_|_notes$|_agent$|post_process", re.I)
_PERSON = re.compile(rb'(<metadata name="[^"]*(?:Designer|User|Author|Owner|Mail|Date)[^"]*">)[^<]*', re.I)
# "C:\\Users\\somebody\\parts\\hull.stl" -> "hull.stl"
_PATH = re.compile(rb'(?<=["\'>\s=])(?:[A-Za-z]:(?:\\\\|\\|/(?!/))|/(?:home|Users|mnt|media|Volumes)/)[^"<>|\r\n]*[\\/]')


@functools.lru_cache(maxsize=500)
def words(path: str, _changed: float) -> str:
    """All the text of a 3MF that is worth looking for a word in: file names, model names, settings."""
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                if _OUT.search(i.filename):
                    continue
                out.append(i.filename)
                if i.filename.endswith(".model"):
                    with z.open(i) as f:
                        out.append(f.read(1 << 16).decode("utf-8", "replace"))
                elif i.filename.endswith(".config"):
                    found = re.findall(r'(?:key="(?:name|plater_name|source_file)" value="|"(?:[a-z_]*settings_id|inherits[a-z_]*|name|notes)": )([^\n]*)', _text(z, i.filename))
                    out.append(" ".join(found))
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError):
        return ""
    return "\n".join(out)


def clean(path: pathlib.Path, to) -> str:
    """
    A copy of a 3MF without what is nobody's business, written to the open file `to`. The models
    and the slicer's settings stay. Answers the text that is in it, to look for words in.
    """
    text = []
    with zipfile.ZipFile(path) as z, zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as out:
        for i in z.infolist():
            if i.is_dir() or _OUT.search(i.filename):
                continue
            text.append(i.filename)
            info = zipfile.ZipInfo(i.filename)   # a fresh one: no dates, no comments
            info.compress_type = zipfile.ZIP_DEFLATED
            small = i.file_size <= MOST and i.filename.endswith((".config", ".json", ".xml", ".rels", ".txt"))
            with z.open(i) as src, out.open(info, "w", force_zip64=True) as dst:
                raw = src.read(MOST + 1 if small else 1 << 16)
                if small and raw.lstrip()[:1] == b"{":
                    try:
                        said = json.loads(raw)
                        raw = json.dumps({k: v for k, v in said.items() if not _MINE.search(k)}, indent=4).encode()
                    except ValueError:
                        pass
                elif i.filename.endswith(".model"):
                    raw = _PERSON.sub(rb"\1", raw)    # those come first in the file, before the models
                if small or i.filename.endswith(".model"):
                    raw = _PATH.sub(b"", raw)
                    text.append(raw.decode("utf-8", "replace"))
                dst.write(raw)
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
    return "\n".join(text)
