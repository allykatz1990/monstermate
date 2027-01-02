"""What lies next to the plates: 3MF files, .md files, notes, and the reading behind the 3D view."""
import io
import json
import pathlib
import re
import shutil
import struct
import subprocess
import zipfile

import pytest
from conftest import ROOT, wait_for
from test_projects import add_zip, items, look, new, on_plate, plate, zipped

from app import projects, threemf


def slicer_project(*plates, sliced=False) -> bytes:
    """A 3MF with the two small files Orca-family slicers write. plates: lists of model names."""
    names = list(dict.fromkeys(n for p in plates for n in p))
    number = {n: 2 * i + 2 for i, n in enumerate(names)}
    objects = "".join(f'<object id="{number[n]}">\n<metadata key="name" value="{n}"/>\n<part id="1" subtype="normal_part">\n<metadata key="name" value="inner {n}"/>\n</part>\n</object>\n' for n in names)
    on = "".join("<plate>\n" + f'<metadata key="plater_id" value="{i}"/>\n' + "".join(
        f'<model_instance>\n<metadata key="object_id" value="{number[n]}"/>\n</model_instance>\n' for n in p) + "</plate>\n" for i, p in enumerate(plates, 1))
    info = "".join("<plate>\n" + "".join(f'<object identify_id="9" name="{n}" skipped="false" />\n' for n in p) + "</plate>\n" for p in plates)
    return zipped({"3D/3dmodel.model": b"<model/>", **({"Metadata/slice_info.config": f"<config>{info}</config>".encode()} if sliced else
                   {"Metadata/model_settings.config": f"<config>{objects}{on}</config>".encode()})})


GUIDE = "# Build\n\nGlue it.\n".encode()
MIX = {"full/batch one/1229-2053-lid_1_plate(02)_PETG_0.2_1h.gcode": on_plate("lid_1.stl_id_0_copy_0", "hull_4.stl_id_1_copy_0"),
       "full/batch two/1229-2053-lid_1_plate(02)_PETG_0.2_1h.gcode": on_plate("lid_1.stl_id_0_copy_0", "hull_5.stl_id_1_copy_0"),
       "full/batch one/lid_1_plate(02).3mf": slicer_project(["lid_1.stl", "hull_4.stl"]),
       "full/batch two/Plate 2.3MF": slicer_project(["lid_1.stl", "hull_5.stl"]),
       "full/odd one.3mf": b"not really a zip", "full/batch one/plate-2-notes.md": b"Slow down.", "build_instructions.md": GUIDE, "full/a.step": b"x"}


# --- which plate a 3MF belongs to -------------------------------------------------------

def test_reading_a_3mf(tmp_path):
    p = tmp_path / "a.3mf"
    read = lambda data: p.write_bytes(data) and threemf.read(p)
    assert read(slicer_project(["hull_3.stl", "lid &amp; 1.stl", "hull_3.stl"], ["deck.step"])) == [{"hull_3": 2, "lid & 1": 1}, {"deck": 1}]
    assert read(slicer_project(["hull_3.stl"], sliced=True)) == [{"hull_3": 1}]
    assert read(zipped({"3D/3dmodel.model": b"<model/>"})) == [] and read(b"nothing like it") == []
    assert read(zipped({"Metadata/model_settings.config": b"<plate>" + b" " * 6_000_000})) == []     # not read to the end


def fits(name, stage, files, plates=()):
    """files: {id: (stage, file name, parts)}"""
    rows = {i: {"stage": s, "parts": {p: 1 for p in parts}} for i, (s, n, parts) in files.items()}
    return threemf.match(projects.base_title(name), stage, [{p: 1 for p in x} for x in plates], rows, {i: (projects.title(n), "") for i, (_, n, _) in files.items()})


def test_finding_its_plate():
    f = {"a": ("batch one", "1229-2053-lid_1_plate(02)_PETG_0.2_1h.gcode", ["lid_1", "hull_4"]),
         "b": ("batch two", "1229-2053-lid_1_plate(02)_PETG_0.2_1h.gcode", ["lid_1", "hull_5"]),
         "c": ("batch two", "1229-2053-lid_1_plate(11)_PETG_0.2_1h.gcode", ["lid_1", "hull_5"])}
    assert fits("lid_1_plate(02).3mf", "batch one", f) == ["a"] and fits("lid_1_plate_2.gcode.3mf", "Batch 2", f) == ["b"]
    assert fits("lid_1_plate(02).3mf", "3mf/batch two", f) == ["b"]                   # a folder that only says "3MF files"
    assert fits("lid_1_plate(02).3mf", "", f) == []                                   # could be either
    assert fits("lid_1_plate(02).3mf", "", f, [["hull_4", "lid_1"]]) == ["a"]        # its parts decide
    assert fits("whatever.3mf", "batch one", f, [["hull_4", "lid_1"]]) == ["a"]
    assert fits("whatever.3mf", "batch two", f, [["hull_5", "lid_1"]]) == []          # two plates with the same parts
    assert fits("plate 11.3mf", "", f) == ["c"] and fits("Batch two plate 11.3mf", "batch two", f) == ["c"]
    assert fits("propeller plate 11.3mf", "", f) == [] and fits("plate 11.3mf", "", f, [["seat"]]) == []      # something speaks against it
    assert fits("all of it.3mf", "", f, [["lid_1", "hull_4"], ["seat"], ["hull_5", "lid_1"]]) == ["a"]
    # twins in a file with a whole batch: as many in the 3MF as there are plates, so all of them are its own
    left = [["lid_1", "hull_5"], ["hull_5", "lid_1"], ["lid_1", "hull_4"]]
    assert fits("all of it.3mf", "", f, left) == ["b", "c", "a"] and fits("all of it.3mf", "batch two", f, left) == ["b", "c", "a"]
    assert fits("all of it.3mf", "", f, left[1:]) == ["a"]                                  # one twin too few: it can't say which


# --- files coming in, and out again ---------------------------------------------------------

def test_a_mixed_zip_is_sorted_out(send_rig):
    pid = new(send_rig)
    add_zip(send_rig, pid, MIX)
    p = look(send_rig, pid)
    assert p["work"]["error"] == "" and p["work"]["added"] == 7
    assert [s["name"] for s in p["stages"]] == ["batch one", "batch two"] and p["files"] == 2     # the guide outside "full" changes nothing
    assert [(b["folder"], b["title"]) for b in p["bases"]] == [("", "odd one"), ("batch one", "lid_1_plate(02)"), ("batch two", "Plate 2")]
    assert [(d["folder"], d["title"]) for d in p["docs"]] == [("", "Build instructions"), ("batch one", "Plate 2 notes")]
    for s, b in zip(p["stages"], p["bases"][1:]):
        assert s["items"][0]["bases"] == [b["id"]] and b["for"] == [s["items"][0]["id"]]
    assert p["bases"][0]["for"] == []
    # others read project.json themselves: its "files" are plates and nothing else, in a folder of plates and nothing else
    stored = json.loads((send_rig.data / "projects" / pid / "project.json").read_text())
    assert all(f["name"].endswith(".gcode") for f in stored["files"].values()) and len(stored["files"]) == 2
    assert all(x.suffix == ".gcode" for x in (send_rig.data / "projects" / pid / "files").rglob("*") if x.is_file())
    assert send_rig.app.get("/api/projects").json()["projects"][0]["files"] == 2

    got = send_rig.app.get(f"/api/projects/{pid}/bases/{p['bases'][1]['id']}/file")
    assert got.content == MIX["full/batch one/lid_1_plate(02).3mf"] and "attachment" in got.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(send_rig.app.get(f"/api/projects/{pid}/bases.zip").content))
    assert z.testzip() is None and sorted(z.namelist()) == ["batch one/lid_1_plate(02).3mf", "batch two/Plate 2.3MF", "odd one.3mf"]
    assert z.read("batch two/Plate 2.3MF") == MIX["full/batch two/Plate 2.3MF"]
    doc = send_rig.app.get(f"/api/projects/{pid}/docs/{p['docs'][0]['id']}/file")
    assert doc.content == GUIDE and doc.headers["content-type"] == "application/octet-stream" and doc.headers["x-content-type-options"] == "nosniff"

    # gone one by one, and the plates stay
    for on in ("bases", "docs"):
        send_rig.app.post(f"/api/projects/{pid}/{on}/{p[on][0]['id']}/delete", json={}).raise_for_status()
    q = look(send_rig, pid)
    assert (len(q["bases"]), len(q["docs"]), q["files"]) == (2, 1, 2)
    assert len([x for x in (send_rig.data / "projects" / pid).rglob("*") if x.suffix.lower() in (".3mf", ".md")]) == 3
    assert send_rig.app.get(f"/api/projects/{pid}/files/{q['bases'][0]['id']}/gcode").status_code == 409          # not a plate
    assert send_rig.app.get(f"/api/projects/{pid}/thumbs/x/file").status_code == 404


def test_adding_them_to_the_project_you_have(send_rig):
    """The plates are there already, checked off and named. Only what's new goes in, and nothing else moves."""
    pid = new(send_rig)
    add_zip(send_rig, pid, {k: v for k, v in MIX.items() if k.endswith(".gcode")})
    fid = items(send_rig, pid)["batch one"][0]["id"]
    send_rig.app.post(f"/api/projects/{pid}/files/{fid}/printed", json={"printed": True})
    send_rig.app.post(f"/api/projects/{pid}/files/{fid}/name", json={"title": "My plate"})
    before = items(send_rig, pid)["batch one"][0]
    sent = [{"path": k, "size": len(v)} for k, v in MIX.items()]
    plan = send_rig.app.post(f"/api/projects/{pid}/plan", json=sent).json()
    assert [x["skip"] for x in plan] == [True, True, False, False, False, False, False, True]
    for (_, data), x in zip(MIX.items(), plan):
        if not x["skip"]:
            assert send_rig.app.put(f"/api/projects/{pid}/file", params={"path": x["path"]}, content=data).json() == {"added": True, "what": "new"}
    after = items(send_rig, pid)["batch one"][0]
    assert after.pop("bases") and before.pop("bases") == [] and after == before
    # a typo fixed in a guide keeps its size: it's sent again, and only then known to be new or not
    plan = send_rig.app.post(f"/api/projects/{pid}/plan", json=sent).json()
    assert [x["path"] for x in plan if not x["skip"]] == ["batch one/plate-2-notes.md", "build_instructions.md"]
    put = lambda data: send_rig.app.put(f"/api/projects/{pid}/file", params={"path": "build_instructions.md"}, content=data).json()["added"]
    old = look(send_rig, pid)["docs"][0]
    assert put(GUIDE) is False and put(GUIDE.replace(b"Glue", b"Weld")) is True
    fresh = look(send_rig, pid)["docs"][0]
    assert fresh["id"] == old["id"] and fresh["size"] == old["size"] and fresh["version"] != old["version"] and len(look(send_rig, pid)["docs"]) == 2
    r = send_rig.app.put(f"/api/projects/{pid}/file", params={"path": "big.md"}, content=b"x" * 5_000_001)
    assert r.status_code == 409 and "5 MB" in r.json()["detail"] and not list((send_rig.data / "tmp").iterdir())


def test_a_project_from_before_still_opens(send_rig):
    """0.4.0 knew nothing of bases, docs and notes. Its project.json has to work as it is, and 0.4.0 has to be able to read ours."""
    pid = new(send_rig)
    add_zip(send_rig, pid, {"a/x.gcode": plate()})
    path = send_rig.data / "projects" / pid / "project.json"
    assert set(json.loads(path.read_text())) == {"name", "created", "order", "files", "sorted"}
    p = look(send_rig, pid)
    assert p["bases"] == p["docs"] == [] and p["note"] is None and p["stages"][0]["note"] is None
    assert send_rig.app.get(f"/api/projects/{pid}/bases.zip").status_code == 409


def test_notes(send_rig):
    pid = new(send_rig)
    add_zip(send_rig, pid, MIX)
    note = lambda text, stage=None: send_rig.app.post(f"/api/projects/{pid}/note", json={"stage": stage, "text": text})
    assert note("  For the whole boat\r\n").is_success and note("Print 11 first\n<b>", "batch one").is_success
    assert note("x", "batch nine").status_code == 409 and "20,000" in note("x" * 20_001).json()["detail"]
    send_rig.stop("app", hard=True)
    send_rig.start_app()
    p = look(send_rig, pid)
    assert p["note"]["text"] == "For the whole boat" and [(s["note"] or {}).get("text") for s in p["stages"]] == ["Print 11 first\n<b>", None]
    assert send_rig.app.get("/api/projects").json()["projects"][0]["note"]["text"] == "For the whole boat"
    note(" "), note("", "batch one")
    p = look(send_rig, pid)
    assert p["note"] is None and p["stages"][0]["note"] is None


# --- STL files: on which plates they are, and off to Pi Slicer ----------------------------------

STLS = {"parts/hull_3.stl": b"hull", "parts/Lid 1.STL": b"lid", "old/hull_3.stl": b"older", "parts/seat.stl": b"seat"}
PAIR = {"a/p1.gcode": on_plate("hull_3.stl_id_0_copy_0", "hull_3.stl_id_0_copy_1", "lid_1.stl_id_1_copy_0", "rail.stl_id_2_copy_0"), "b/p2.gcode": plate()}


def test_stl_files_find_their_plates(send_rig):
    pid = new(send_rig)
    add_zip(send_rig, pid, PAIR)
    for path in ("old/hull_3.stl", "parts/hull_3.stl", "parts/Lid 1.STL", "parts/seat.stl"):
        assert send_rig.app.put(f"/api/projects/{pid}/file", params={"path": path}, content=STLS[path]).json() == {"added": True, "what": "new"}
    p = look(send_rig, pid)
    by = {(m["folder"], m["title"]): m for m in p["models"]}
    one, two = (s["items"][0] for s in p["stages"])
    assert [(x["name"], x["count"]) for x in one["parts"]] == [("hull_3", 2), ("lid_1", 1), ("rail", 1)] and two["parts"] == []
    # two files of one name: the one added last comes first. A space in the file's name is an underscore in the G-code
    assert [x["stls"] for x in one["parts"]] == [[by["parts", "hull_3"]["id"], by["old", "hull_3"]["id"]], [by["parts", "Lid 1"]["id"]], []]
    assert by["parts", "hull_3"]["on"] == by["old", "hull_3"]["on"] == [one["id"]] and by["parts", "seat"]["on"] == []
    # plates stay plates, for those who read along
    stored = json.loads((send_rig.data / "projects" / pid / "project.json").read_text())
    assert len(stored["files"]) == 2 and not list((send_rig.data / "projects" / pid / "files").rglob("*.[sS][tT][lL]"))
    assert send_rig.app.get("/api/projects").json()["projects"][0]["files"] == 2
    z = zipfile.ZipFile(io.BytesIO(send_rig.app.get(f"/api/projects/{pid}/models.zip").content))
    assert z.testzip() is None and {n: z.read(n) for n in z.namelist()} == STLS
    assert send_rig.app.get(f"/api/projects/{pid}/models/{by['parts', 'seat']['id']}/file").content == b"seat"
    plan = send_rig.app.post(f"/api/projects/{pid}/plan", json=[{"path": "parts/seat.stl", "size": 4}]).json()
    assert [x["path"] for x in plan] == ["parts/seat.stl"]
    send_rig.app.post(f"/api/projects/{pid}/models/{by['parts', 'seat']['id']}/delete", json={}).raise_for_status()
    assert len(look(send_rig, pid)["models"]) == 3


def test_plates_from_before_learn_their_parts(send_rig):
    """Up to 0.5.0 a plate's parts were only read when it was renamed. After the update they are read by themselves."""
    pid = new(send_rig)
    add_zip(send_rig, pid, PAIR)
    send_rig.stop("app")
    path = send_rig.data / "projects" / pid / "project.json"
    stored = json.loads(path.read_text())
    for f in stored["files"].values():
        del f["parts"]
    path.write_text(json.dumps(stored))
    send_rig.start_app()
    wait_for(lambda: look(send_rig, pid)["stages"][0]["items"][0]["parts"], what="the parts")


def test_handing_a_plate_to_pi_slicer(send_rig):
    pid = new(send_rig)
    add_zip(send_rig, pid, {**PAIR, **STLS})
    ids = {(m["folder"], m["title"]): m["id"] for m in look(send_rig, pid)["models"]}
    ask = lambda *parts: send_rig.app.post(f"/api/projects/{pid}/slice", json={"name": "Plate 1", "parts": [dict(zip(("id", "as_is", "mirrored"), x)) for x in parts]})
    hull, lid, seat = ids["parts", "hull_3"], ids["parts", "Lid 1"], ids["parts", "seat"]
    r = ask((hull, 1, 1), (lid, 1, 0), (seat, 0, 0)).json()
    assert r["path"] == "/?upload=up1" and r["pislicer"].startswith("http://")
    taken = lambda: send_rig.add.get("/taken").json()
    assert taken() == [{"plan": {"name": "Plate 1", "parts": [{"as_is": 1, "mirrored": 1}, {"as_is": 1, "mirrored": 0}]},
                        "files": [["hull_3.stl", "hull"], ["Lid 1.stl", "lid"]]}]
    for parts, why in (([(hull, 0, 0)], "at least one"), ([("nope", 1, 0)], "No such file"), ([(hull, "x", 0)], "number")):
        bad = ask(*parts)
        assert bad.status_code in (400, 404, 409) and why in bad.json()["detail"], bad.text
    send_rig.add.post("/fake/set", json={"refuse": "hull_3.stl can't be read"})
    assert "can't be read" in ask((hull, 1, 0)).json()["detail"]
    # a Pi Slicer that wasn't updated yet: one part as it is still works, and the rest says what's needed
    send_rig.add.post("/fake/set", json={"refuse": "", "old": True})
    assert ask((hull, 1, 0)).json()["path"] == "/?upload=up2" and taken()[1] == {"plan": None, "files": [["hull_3.stl", "hull"]]}
    assert all("0.4.0" in ask(*x).json()["detail"] for x in ([(hull, 0, 1)], [(hull, 1, 0), (lid, 1, 0)])) and len(taken()) == 2
    send_rig.stop("addons")
    assert "isn't answering" in ask((hull, 1, 0)).json()["detail"]


def step(flip=False, turn=0, tall=3.0) -> list:
    """Two blocks in an L, one higher than the other, as (corner, corner, top). From above it has a left and a right version."""
    s = -1 if flip else 1
    out = [sorted((s * a, s * b)) + [c, d, h] for a, b, c, d, h in ((0, 40, 0, 10, 2.0), (0, 10, 10, 30, tall))]
    return [sorted((-d, -c)) + [a, b, h] for a, b, c, d, h in out] if turn else out


def printed(name, blocks, x, y) -> str:
    """Those blocks as a slicer would print them, in 0.2 mm layers."""
    out = []
    for n in range(1, 16):
        out.append(f";LAYER_CHANGE\n;HEIGHT:0.2\nG1 Z{n * 0.2:.1f}\nEXCLUDE_OBJECT_START NAME={name}\n;TYPE:Outer wall")
        for a, b, c, d, h in blocks:
            if n * 0.2 <= h + 0.01:
                v = c + 0.2
                while v < d:
                    out.append(f"G1 X{x + a + 0.2:.2f} Y{y + v:.2f}\nG1 X{x + b - 0.2:.2f} E1")
                    v += 0.4
        out.append(f"EXCLUDE_OBJECT_END NAME={name}")
    return "\n".join(out)


def stl(blocks) -> bytes:
    """Boxes as a binary STL."""
    t = b""
    for a, b, c, d, h in blocks:
        p = [(x, y, z) for z in (5, 5 + h) for x, y in ((a, c), (b, c), (b, d), (a, d))]       # not standing on zero: no slicer minds
        for q in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            for tri in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
                t += struct.pack("<12fH", 0, 0, 0, *(v for i in tri for v in p[i]), 0)
    return bytes(80) + struct.pack("<I", len(t) // 50) + t


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_telling_mirrored_parts_apart(tmp_path):
    """The browser's shape check, run in Node: turned parts, mirrored ones, another version, and one that looks the same both ways."""
    bar = [[0, 30, 0, 12, 3.0]]
    (tmp_path / "a.gcode").write_text("M83\n" + "\n".join((
        printed("ell.stl_id_0_copy_0", step(), 20, 20), printed("ell.stl_id_0_copy_1", step(turn=1), 120, 20),
        printed("ell.stl_id_0_copy_2", step(flip=True), 120, 100), printed("ell.stl_id_0_copy_3", step(flip=True, turn=1), 220, 150),
        printed("bar.stl_id_1_copy_0", bar, 20, 200))))
    (tmp_path / "ell.stl").write_bytes(stl(step()))
    (tmp_path / "old.stl").write_bytes(stl(step(tall=1.0)))
    (tmp_path / "bar.stl").write_bytes(stl(bar))
    script = f"""const S = require({json.dumps(str(ROOT / "app/static/shape-worker.js"))}), {{ Reader }} = require({json.dumps(str(ROOT / "app/static/gcode-worker.js"))});
    const fs = require("fs"), read = (n) => new Uint8Array(fs.readFileSync(process.argv[1] + "/" + n)), one = (n) => ({{ t: S.readStl(read(n).buffer) }});
    const all = {{ ell: one("ell.stl"), old: one("old.stl"), bar: one("bar.stl") }};
    const go = (ell) => {{ const r = new Reader({{ apart: true }}); r.feed(read("a.gcode")); return S.judge(r.end(), {{ all, for: {{ ell, bar: ["bar"] }} }}).map((p) => [p.model, p.stl, p.mirrored, p.fits, p.sure]); }};
    console.log(JSON.stringify([go(["old", "ell"]), go(["old"])]));"""
    out = subprocess.run(["node", "-e", script, str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    right, wrong = json.loads(out.stdout)
    assert right == [["ell", "ell", False, True, True], ["ell", "ell", False, True, True], ["ell", "ell", True, True, True], ["ell", "ell", True, True, True],
                     ["bar", "bar", False, True, False]]
    assert [x[3] for x in wrong] == [False] * 4 + [True]


# --- the page and the 3D view ------------------------------------------------------------------

def test_files_for_the_3d_view(send_rig):
    pid = new(send_rig)
    add_zip(send_rig, pid, MIX)
    fid = items(send_rig, pid)["batch one"][0]["id"]
    r = send_rig.app.get(f"/api/projects/{pid}/files/{fid}/gcode")
    assert r.content == next(iter(MIX.values())) and int(r.headers["content-length"]) == len(r.content)
    (send_rig.data / "projects" / pid / "files" / "batch one").rename(send_rig.data / "elsewhere")
    assert "gone from the disk" in send_rig.app.get(f"/api/projects/{pid}/files/{fid}/gcode").json()["detail"]
    job = send_rig.app.get("/api/files").json()[0]["id"]
    assert send_rig.app.get(f"/api/files/{job}/gcode").content.startswith(b"G1 X1\n")
    assert send_rig.app.get("/api/files/nope/gcode").status_code == 409
    page = send_rig.app.get("/")
    csp = page.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "{version}" not in page.text and not re.search(r"<script(?! src=)|\son\w+=", page.text)
    for src in re.findall(r'(?:src|href)="(/static/[^"]+)"', page.text):
        assert send_rig.app.get(src).is_success, src
    icons = send_rig.app.get("/static/manifest.webmanifest").json()["icons"]
    assert all(send_rig.app.get(i["src"]).content.startswith(b"\x89PNG") for i in icons)
    assert all(send_rig.app.get("/static/" + u).is_success for u in re.findall(r"url\(([^)]+)\)", send_rig.app.get("/static/style.css").text))


LINES = """;TYPE:Custom
G92 E0
G1 X0 Y0 Z0.3 F3000
G1 X100 E9 ; the purge line is no part of the print
; bed_shape = 0x0,250x0,250x250,0x250
M83
;LAYER_CHANGE
;HEIGHT:0.2
G1 Z.2
EXCLUDE_OBJECT_START NAME='hull_3.stl_id_0_copy_0'
;TYPE:Inner wall
;WIDTH:0.45
G1 X10 Y10
G1 X20 E1
G1 X30 E1
G1 X30 Y10.01 E.01
G1 X40 Y30 E2
;TYPE:Outer wall
G1 X50 Y30 F100
G3 X50 Y30 I-10 J0 E5
EXCLUDE_OBJECT_END NAME='hull_3.stl_id_0_copy_0'
;LAYER_CHANGE
G1 Z.4
M82
G92 E0
;TYPE:Sparse infill
G1 X0 Y0
G1 X10 Y0 E1
G1 X10 Y10 E1
G1 X0 Y10 E2
;TYPE:Top surface
G91
G1 X5 E.1
G90
;TYPE:Custom
G1 X200 Y200 E99"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_reading_the_lines(tmp_path):
    """The browser's reader, run in Node. In pieces of 7 bytes, so every line is cut somewhere."""
    (tmp_path / "a.gcode").write_text(LINES)
    script = f"""const {{ Reader, SCALE, SHIFT }} = require({json.dumps(str(ROOT / "app/static/gcode-worker.js"))});
    const b = require("fs").readFileSync(process.argv[1]), r = new Reader();
    for (let i = 0; i < b.length; i += 7) r.feed(new Uint8Array(b.subarray(i, i + 7)));
    const p = r.end(), list = (l) => Array.from({{ length: l.n }}, (_, i) => [...l.words.subarray(i * 8, i * 8 + 4)].map((v) => +(v / SCALE - SHIFT).toFixed(2))
      .concat([l.words[i * 8 + 4] / 100, l.words[i * 8 + 5], p.kinds[l.bytes[i * 16 + 14]], p.parts[l.bytes[i * 16 + 15]]]));
    console.log(JSON.stringify({{ ...p, shell: list(p.shell), inside: list(p.inside), ends: [p.shell.ends, p.inside.ends] }}));"""
    out = subprocess.run(["node", "-e", script, str(tmp_path / "a.gcode")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    p = json.loads(out.stdout)
    assert p["heights"] == [0.2, 0.4] and p["bed"] == [0, 0, 250, 250] and p["parts"] == ["", "hull_3"]
    walls = [x for x in p["shell"] if x[6] == "Inner wall"]                    # the whole first layer counts as seen from outside
    assert walls == [[10, 10, 30, 10.02, 0.2, 0, "Inner wall", "hull_3"], [30, 10.02, 40, 30, 0.2, 0, "Inner wall", "hull_3"]]
    circle = [x for x in p["shell"] if x[6] == "Outer wall"]
    assert 20 < len(circle) < 120 and all(abs(((x[0] - 40) ** 2 + (x[1] - 30) ** 2) ** 0.5 - 10) < 0.05 for x in circle) and circle[-1][2:4] == [50, 30]
    assert p["inside"] == [[0, 0, 10, 0, 0.4, 1, "Infill", ""], [10, 10, 0, 10, 0.4, 1, "Infill", ""]]      # E1 after E1 is a travel move
    assert p["shell"][-1] == [0, 10, 5, 10, 0.4, 1, "Top surface", ""]
    assert p["ends"] == [[len(p["shell"]) - 1, len(p["shell"])], [0, 2]] and p["high"][0] == 50
