"""
guide.py: read the print settings out of a project's .md files.

People write these guides for people: a table with one line per part, a sentence above it
that counts for all of them ("No supports. 4 walls, 25% infill"), and somewhere else a
warning not to print the old version. This reads what it can recognize, and says for each
value where it came from, because the batch screen (batch.js) shows everything for you to
check before anything is sliced. It never guesses: what isn't there is left out.

A guide can only set the handful of plain values below. Its text is never run, never sent
to the slicer as settings of its own, and never decides what gets printed.

read(docs, names) -> {name: {values: {key: value}, from: {key: "row" | "all"}, lies, note,
                             doc, order, skip}}
"""
import re

MATERIALS = ("PETG", "PCTG", "PLA", "ASA", "ABS", "TPU", "PA", "PC", "PP", "HIPS", "PVA")
_MATERIAL = re.compile(r"(?<![A-Za-z])(" + "|".join(MATERIALS) + r")(?:\+|-CF|-GF)?(?![A-Za-z])")       # capitals only: "pa" and "pc" are words too
# What a column is about, by the words in its head. The first one that fits counts.
_COLUMNS = (("count", r"^(#|x|n|no\.?|pcs|pieces|number|amount|how many|(needed )?per \w+)$|qty|quantity|count|copies"), ("material", r"material|filament|plastic"),
            ("walls", r"walls?|perimeter|wall loops"), ("infill_pct", r"infill|density"), ("supports", r"supports?"), ("layer_height", r"layer height|layer \(mm\)|^layers?$"),
            ("lies", r"orient|lies|lay|bed|position|print(ed)? face|side down"), ("hours", r"hours?|time|duration"))
_NUMBER = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
_DONT = re.compile(r"(do not|don'?t|never|no need to) (re)?print|not (to be )?printed|leave (it|them|this|these) out", re.I)


# "1 as is + 1 mirrored", "2 + 2 mirrored", "1 as is (left) + 1 mirrored (right)"
_PAIR = r"(\d+)(?: as is)?(?: \([^)]*\))? ?(?:\+|and|,) ?(\d+) mirrored"


def _plain(text: str) -> str:
    """Without the marks of Markdown: **bold**, `code`, [links](...)."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text.replace("’", "'"))
    return re.sub(r"[*`]|(?<!\w)_|_(?!\w)", "", text).strip()


def _cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _blocks(text: str):
    """The guide in pieces: (section number, "text" or "table", lines)."""
    section, kind, lines, fence = 0, "text", [], False
    for line in text.splitlines() + [""]:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:                          # a code block says nothing about the parts
            continue
        now = "table" if line.lstrip().startswith("|") else "text"
        head = re.match(r"#{1,6}\s", line)
        if lines and (now != kind or head or not line.strip()):
            yield section, kind, lines
            lines = []
        if head:
            section += 1
        kind = now
        if line.strip():
            lines.append(line)


def values(text: str) -> dict:
    """Settings a sentence or a table cell mentions: "ASA, 4 walls, 25% infill, no supports"."""
    out, t = {}, _plain(text)
    low = t.lower()
    found = {m[1] for m in _MATERIAL.finditer(t)}
    if len(found) == 1:                    # two materials in one sentence: that's a comparison, or a choice
        out["material"] = found.pop()
    if m := re.search(r"(\d+)\s*(?:x\s*)?(?:walls?|perimeters?|wall loops)\b", low):
        out["walls"] = int(m[1])
    if m := re.search(r"(\d+)\s*%\s*(?:[a-z]+ ){0,2}infill|infill[:\s]+(?:of |at )?(\d+)\s*%", low):
        out["infill_pct"] = int(m[1] or m[2])
    if m := re.search(r"(0?\.\d+)\s*mm (?:layers?\b(?! lines)|layer height)|layer height[:\s]+(?:of )?(0?\.\d+)", low):
        out["layer_height"] = float(m[1] or m[2])
    if re.search(r"\bno supports?\b|\bwithout supports?\b|supports?:? (off|none|no)\b|needs? no supports?", low):
        out["supports"] = False
    elif re.search(r"\b(with|needs?|turn on|use) supports?\b|supports?:? (on|yes)\b", low):
        out["supports"] = True
    return {k: v for k, v in out.items() if _sane(k, v)}


def _sane(key: str, v) -> bool:
    low, high = {"walls": (1, 20), "infill_pct": (0, 100), "layer_height": (.04, 1), "count": (1, 50)}.get(key, (None, None))
    return low is None or low <= v <= high


def _cell(key: str, text: str):
    """The value in a cell of a column that is about `key`. None if it isn't plain."""
    t = _plain(text)
    low = t.lower()
    if key == "material":
        m = _MATERIAL.search(t)
        return m[1] if m else None
    if key == "supports":
        return False if re.match(r"(no|none|off|-|–|0)\b|^-$", low) else True if re.match(r"(yes|on|tree|normal|auto|needed)", low) else None
    m = re.match(r"(?:x\s*)?(\d*\.?\d+)", low)
    v = float(m[1]) if m else _NUMBER.get(low.split(" ")[0]) if low else None
    if v is None:
        return None
    v = v if key == "layer_height" else int(v)
    return v if _sane(key, v) else None


def _mentions(text: str, names: dict) -> list[str]:
    """Which files a text names: pi_box, `pi_box.stl`, and with a star for several: pocket_*"""
    low, out = text.lower().replace("\\_", "_"), []
    for key, name in names.items():
        if m := re.search(rf"(?<![\w-]){re.escape(key)}(?:\.stl)?(?![\w-])", low):
            out.append((m.start(), name))
    for m in re.finditer(r"(?<![\w*])([a-z0-9][\w-]*[_-])\*(?!\*)", low):
        out += [(m.start(), name) for key, name in names.items() if key.startswith(m[1])]
    return list(dict.fromkeys(n for _, n in sorted(out)))


def _table(lines: list[str], names: dict):
    """A table with files in it: [(files, values, lies, note)]. Else its settings for all, as {..}."""
    rows = [_cells(x) for x in lines if not re.fullmatch(r"[\s|:-]+", x)]
    if len(rows) < 2:
        return [], {}
    head, rows = [_plain(c).lower() for c in rows[0]], rows[1:]
    hits = [sum(bool(_mentions(r[i], names)) for r in rows if i < len(r)) for i in range(len(head))]
    at = max(range(len(head)), key=lambda i: hits[i])
    if not hits[at]:                       # "Layer height | 0.2 mm": a setting on each line
        general = {}
        for r in rows if len(head) == 2 or len(head) == 3 else []:
            key = next((k for k, words in _COLUMNS if k not in ("count", "lies", "hours") and re.search(words, _plain(r[0]).lower())), None)
            v = _cell(key, r[1]) if key and len(r) > 1 else None
            if v is not None and not re.search(r"first layer|top|bottom", r[0].lower()):
                general.setdefault(key, v)
        return [], general
    about = {}
    for i, h in enumerate(head):
        key = next((k for k, words in _COLUMNS if re.search(words, h)), None)
        if i != at and key and key not in about.values():
            about[i] = key
    out = []
    for r in rows:
        files = _mentions(r[at], names) if at < len(r) else []
        if not files:
            continue
        v, lies, rest = {}, "", []
        for i, c in enumerate(r):
            key = about.get(i)
            if key == "lies":
                lies = _plain(c)
            elif key == "hours":
                pass
            elif key:
                got = _cell(key, c)
                if got is not None:
                    v[key] = got
                if key == "count" and not re.fullmatch(r"\D?\d+\D?", _plain(c)) and _plain(c):
                    rest.append(_plain(c))      # "16 for one lantern: 4 of each": shown, so you can judge it
            elif i != at:
                rest.append(_plain(c))
        note = " ".join(x for x in rest if x) if len(files) < 4 else ""      # a line about many files says little about each
        said = " ".join(_plain(c) for i, c in enumerate(r) if i != at)
        if m := re.search(_PAIR, said, re.I):
            v["count"], v["mirrored"] = int(m[1]), int(m[2])
        elif re.search(r"\bhalf mirrored\b", said, re.I) and v.get("count", 0) % 2 == 0 and v.get("count"):
            v["count"] = v["mirrored"] = v["count"] // 2
        out.append((files, {**values(note), **v}, lies, note))
    return out, {}


def _listed(text: str, names: dict) -> dict:
    """Counts in running text: `rail_post` 15, `corner_post`: 2 + 2 mirrored, `_side`: 1 each, 3 of each `hull_`"""
    out, t = {}, re.sub(r"\*\*", "", text)
    for m in re.finditer(r"`([\w-]+)(?:\.stl)?`:? (\d{1,2})\b(?! ?(?:%|mm|cm|m\b|g\b|h\b|x\b|walls?)|\.\d)", t):
        pair = re.match(_PAIR, t[m.start(2):], re.I)
        out |= {n: {"count": int(pair[1] if pair else m[2]), **({"mirrored": int(pair[2])} if pair else {})} for n in _called(m[1], names) if n not in out}
    for m in re.finditer(r"(\d{1,2}) of each `([\w-]+)`", t):
        out |= {n: {"count": int(m[1])} for n in _called(m[2], names) if n not in out}
    return {n: v for n, v in out.items() if all(_sane("count", x) or not x for x in v.values())}


def _called(word: str, names: dict) -> list[str]:
    """The files a word in a guide means: its name, or for `_side` and `hull_` all that end or begin like that."""
    w = word.lower()
    if w in names:
        return [names[w]]
    return [n for key, n in names.items() if (w.startswith("_") and key.endswith(w)) or (w.endswith("_") and key.startswith(w))]


def read(docs: list[tuple[str, str]], stems: list[str], folder: str = "", others: list[str] = ()) -> dict:
    """
    docs: [(title, text)], the most important one first. stems: file names without .stl.
    folder: where these files are, others: the project's other folders. A line of a table
    that names another folder isn't about these files.
    """
    names = {s.lower(): s for s in stems}
    mine = folder.split("/")[-1].lower()
    strange = {o.split("/")[-1].lower() for o in others} - {mine, ""}
    cell = lambda line: _plain(_cells(line)[0]).lower()                 # noqa: E731
    out: dict[str, dict] = {}
    for title, text in docs:
        blocks = list(_blocks(text))
        told: set = set()
        rows, general, twice = [], {}, set()       # general: {section: settings said for everything in it}
        counts: dict = {}                  # {name: (section, {count, mirrored})}
        whole: list = []                   # sections with a line about all of this folder
        for section, kind, lines in blocks:
            if kind == "table":
                lines = [x for x in lines if cell(x) not in strange]
                if mine and (own := [x for x in lines if cell(x) == mine]):        # a line about this whole folder
                    general.setdefault(section, {})
                    whole.append(section)
                    if (m := re.search(r"\b(\d{1,2}) of each\b(?! `)", " ".join(own))) and not re.search(r"\b(except|rest|but)\b", " ".join(own)):
                        counts = {**{n: (section, {"count": int(m[1])}) for n in stems}, **counts}
                found, said = _table(lines, names)
                rows += [(len(found), section, *r) for r in found]
                general.setdefault(section, {}).update(said)
                for line in lines:
                    counts.update({n: (section, v) for n, v in _listed(line, names).items()})      # a table knows better than a sentence
                    told |= set(_listed(line, names))
            else:
                counts.update({n: (section, v) for n, v in _listed(" ".join(lines), names).items() if n not in counts and n not in told})
                for s in re.split(r"(?<=[.!?:])\s+(?=[A-Z*`\d-])", " ".join(lines)):
                    if not _mentions(s, names):
                        for k, v in values(s).items():
                            if general.setdefault(section, {}).setdefault(k, v) != v:
                                twice.add((section, k))      # "Hulls: 5 walls. Everything else: 3 walls."
        for section, k in twice:                             # which one counts for which part can't be told, so neither does
            general[section].pop(k, None)
        # The table that names the most files is the print table. Another one may mention a part by the way.
        rows = [r[1:] for r in sorted(rows, key=lambda r: -r[0])]
        listed = {f for _, files, *_ in rows for f in files}
        # A section with settings and no parts of its own ("Same for every part") counts for all of them.
        everywhere: dict = {}
        for section, said in general.items():
            head = " ".join(next((x for s, k, x in blocks if s == section), [])[:1]).lower()
            if section not in {r[0] for r in rows} and re.search(r"print|slic|setting|every|all parts", head):
                everywhere = {**said, **everywhere}
        for section, files, v, lies, note in rows:
            for f in files:
                if f in out:
                    continue
                shared = {**everywhere, **general.get(section, {})}
                out[f] = {"values": {**shared, **v}, "from": {**{k: "all" for k in shared}, **{k: "row" for k in v}},
                          "lies": lies, "note": note, "doc": title, "order": len(out), "first": bool(re.search(r"\bprint (this |it )?(first|before)\b", note, re.I)), "skip": "optional" if re.match(r"optional\b", note, re.I) else ""}
        if not rows:                       # no table at all: "Every file: PETG, 5 walls, 40% infill"
            for section, kind, lines in blocks:
                if kind == "text" and general.get(section) and re.search(r"\b(every|all|each|any) (of )?(the )?(file|part|piece)s?\b", " ".join(lines), re.I):
                    for f in stems:
                        out.setdefault(f, {"values": dict(general[section]), "from": dict.fromkeys(general[section], "all"), "lies": "", "note": "", "doc": title, "order": 10 ** 5, "skip": ""})
        # Files without a line of their own: the ones with a count, and all of a folder that has a line.
        for f, (section, v) in {**{n: (s, {}) for s in whole for n in stems}, **counts}.items():
            shared = {**everywhere, **general.get(section, {})}
            x = out.setdefault(f, {"values": dict(shared), "from": dict.fromkeys(shared, "all"), "lies": "", "note": "", "doc": title, "order": 10 ** 5, "skip": ""})
            if x["from"].get("count") != "row":
                x["values"].update(v)
                x["from"].update(dict.fromkeys(v, "row"))
        for section, kind, lines in blocks:
            if kind != "text":
                continue
            for s in re.split(r"(?<=[.!?])\s+", " ".join(lines)):
                if _DONT.search(_plain(s)):
                    for f in _mentions(s, names):
                        if f not in listed and f not in out:       # a row in the print table has the last word
                            out[f] = {"values": {}, "from": {}, "lies": "", "note": _plain(s), "doc": title, "order": 10 ** 6, "skip": "dont"}
    for f in stems:                        # strap_print_2.stl. Not clip_x4.stl: that one may hold all four already
        if (m := re.search(r"(?:^|[_\- ])(?:print|qty)[_\- ]?(\d{1,2})$", f, re.I)) and _sane("count", int(m[1])):
            x = out.setdefault(f, {"values": {}, "from": {}, "lies": "", "note": "", "doc": "", "order": 10 ** 5, "skip": ""})
            if "count" not in x["values"]:
                x["values"]["count"], x["from"]["count"] = int(m[1]), "name"
    return out
