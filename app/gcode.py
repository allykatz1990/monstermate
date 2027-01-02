"""
gcode.py: what a sliced file says about itself: print time, grams, material, the
printer it was made for, its picture and the parts on the plate.

Orca-family slicers (Anycubic Slicer Next, OrcaSlicer, Bambu Studio, PrusaSlicer)
write all of that as comments at the very start and the very end. Only those two
ends are read, because a big file can be over 100 MB.
"""
import base64
import binascii
import json
import pathlib
import re

HEAD, TAIL = 2_000_000, 1_000_000        # bytes; pictures are at the start, settings at the end


def _seconds(text: str) -> int | None:
    """'1d 2h 3m 4s' -> seconds"""
    parts = re.findall(r"(\d+)\s*([dhms])", text or "")
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in parts) if parts else None


def _picture(text: str) -> bytes | None:
    """The largest PNG or JPEG in the thumbnail blocks."""
    best, size = None, 0
    for w, h, body in re.findall(r"^; thumbnail(?:_JPG|_PNG)? begin (\d+)[x ](\d+)[^\n]*\n(.*?)^; thumbnail(?:_JPG|_PNG)? end", text, re.S | re.M):
        if int(w) * int(h) > size:
            try:
                raw = base64.b64decode(re.sub(r"[;\s]", "", body), validate=True)
            except (binascii.Error, ValueError):
                continue
            if raw.startswith((b"\x89PNG", b"\xff\xd8")):
                best, size = raw, int(w) * int(h)
    return best


class Tools:
    """
    Notices every "T0", "T1"... line while a file streams past, so nobody has to
    read it a second time. Used when the slicer doesn't say which filaments it used.
    """

    def __init__(self):
        self.seen: set[int] = set()
        self._rest = b"\n"

    def feed(self, chunk: bytes):
        data = self._rest + chunk
        at = data.find(b"\nT")
        while at >= 0:
            m = re.match(rb"\nT(\d{1,3})(?=[\s;])", data[at:at + 8])
            if m and int(m[1]) < 16:             # T255 and T1000 are slicer codes, not filaments
                self.seen.add(int(m[1]))
            at = data.find(b"\nT", at + 1)
        self._rest = data[-8:]                   # a "T1" line may be cut in two by the chunks


# How slicers name each object on the plate. The first kind stands near the start of the
# file ("Label objects" or "Exclude objects" on), the second where each one is printed.
_DEFINE = re.compile(rb"^EXCLUDE_OBJECT_DEFINE NAME=(\S+)", re.M)
_COMMENT = re.compile(rb"^; printing object (.+?) id:(\d+) copy (\d+)\s*$", re.M)


def _model(name: str) -> str:
    """'hull_3.stl_id_1_copy_0' -> 'hull_3'"""
    name = re.sub(r"_id_\d+_copy_\d+$", "", name.strip().strip("'\""), flags=re.I)
    return re.sub(r"[._](stl|3mf|step|stp|obj|amf)$", "", name, flags=re.I)


def parts(path: pathlib.Path) -> dict[str, int]:
    """{model: how many are on the plate}, in the slicer's order. Empty if the file doesn't say."""
    with open(path, "rb") as f:
        found = [m.decode("utf-8", "replace") for m in dict.fromkeys(_DEFINE.findall(f.read(HEAD)))]
        if not found:                            # no list at the start: go through the whole file
            seen, rest = {}, b"\n"
            f.seek(0)
            while chunk := f.read(4 << 20):
                for name, i, copy in _COMMENT.findall(rest + chunk):
                    seen[(name.decode("utf-8", "replace"), int(i), int(copy))] = True
                rest = chunk[-300:]
            found = [name for name, _, _ in seen]
    out: dict[str, int] = {}
    for name in map(_model, found):
        if name and "wipe_tower" not in name.lower():
            out[name] = out.get(name, 0) + 1
    return out


def profiles(path: pathlib.Path, tool: int = 0) -> dict:
    """
    {machine, process, filament}: the names of the slicer profiles it was made with, "" for one it doesn't say.
    nozzle: the temperature it prints at after the first layer, or None.
    """
    with open(path, "rb") as f:                  # Orca-family slicers write their settings at the end
        f.seek(max(0, path.stat().st_size - TAIL))
        text = f.read().decode("utf-8", "replace").replace("\r\n", "\n")
    def say(name, between=";"):                  # noqa: E306
        m = re.search(rf"^; ?{name} *= *(.+)$", text, re.M)
        return [x.strip().strip('"') for x in m[1].split(between)] if m else [""]
    of, heat = say("filament_settings_id"), say("nozzle_temperature", ",")       # one for each filament
    heat = heat[tool if tool < len(heat) else 0]
    return {"machine": say("printer_settings_id")[0], "process": say("print_settings_id")[0], "filament": of[tool if tool < len(of) else 0],
            "nozzle": int(heat) if heat.isdigit() else None}


def read(path: pathlib.Path, tools: set[int] = frozenset()) -> tuple[dict, bytes | None]:
    """({seconds, grams, layers, machine, material, tool, color, filaments}, picture)"""
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(HEAD).decode("utf-8", "replace")
        if size > HEAD:
            f.seek(max(HEAD, size - TAIL))
            tail = f.read().decode("utf-8", "replace")
        else:
            tail = ""
    text = (head + "\n" + tail).replace("\r\n", "\n")

    def say(*names: str) -> str:
        """The value of the first '; name = value' or '; name: value' line."""
        for n in names:
            m = re.search(rf"^; ?{re.escape(n)}\s*[:=]\s*(.+)$", text, re.M)
            if m:
                return m[1].strip()
        return ""

    # Which filaments of the list are really used? Anycubic's slicer lists them in
    # paint_info. Otherwise the T lines tell, and with none of those it's the first.
    paint = {}
    try:
        for p in json.loads(say("paint_info") or "[]"):
            paint[int(p["paint_index"])] = p
    except (ValueError, KeyError, TypeError):
        pass
    used = sorted(paint) or sorted(tools) or [0]
    tool = used[0]
    types = [t.strip().strip('"') for t in say("filament_type").split(";")]
    material = str((paint.get(tool) or {}).get("material_type") or (types[tool] if tool < len(types) else types[0])).upper()
    rgb = (paint.get(tool) or {}).get("paint_color")
    grams = re.findall(r"[\d.]+", say("total filament used [g]", "filament used [g]", "total filament weight [g]"))
    layers = say("total layer number", "total layers count")
    seconds = _seconds(say("estimated printing time (normal mode)"))
    if seconds is None:                          # Bambu Studio: "...; total estimated time: 2h 3m 4s"
        m = re.search(r"total estimated time:\s*([\dhdms ]+)", text)
        seconds = _seconds(m[1]) if m else None
    return {"seconds": seconds, "grams": round(sum(map(float, grams)), 1) if grams else None,
            "layers": int(layers) if layers.isdigit() else None,
            "machine": say("printer_model") or say("printer_settings_id"), "material": material, "tool": tool,
            "color": "".join(f"{int(c) & 255:02X}" for c in rgb[:3]) if isinstance(rgb, list) and len(rgb) >= 3 else "",
            "filaments": len(used)}, _picture(head)
