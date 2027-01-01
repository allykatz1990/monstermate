"""
threemf.py: slicer projects (.3mf), and which plate each one belongs to.

A .3mf is a zip. Orca-family slicers (Anycubic Slicer Next, OrcaSlicer, Bambu Studio)
keep small text files in it that say which models stand on which plate. Only those are
read. The models themselves stay packed: nobody needs them here, and they are big.
"""
import functools
import html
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
