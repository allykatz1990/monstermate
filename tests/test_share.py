"""Sharing a project: what goes along, what must stay, and the same zip coming in somewhere else."""
import io
import json
import pathlib
import sys
import zipfile

import pytest
from conftest import wait_for
from test_batch import box
from test_projects import add_zip, items, look, new, plate, zipped

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from app import share, threemf                       # noqa: E402

NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'


def project_3mf(*flipped):
    """A slicer's project with one plate: a "side" for each True (mirrored) or False, and a name, a path and an address in it."""
    out, flat = io.BytesIO(), "0 1 0 0 0 1 100 100 0"
    obj = "".join(f'<object id="{i + 2}"><metadata key="name" value="side.stl"/><part id="1"><metadata key="source_file" value="C:\\Users\\robin\\side.stl"/></part></object>' for i in range(len(flipped)))
    on = "".join(f'<model_instance><metadata key="object_id" value="{i + 2}"/><metadata key="instance_id" value="0"/></model_instance>' for i in range(len(flipped)))
    its = "".join(f'<item objectid="{i + 2}" transform="{-1 if f else 1} 0 0 {flat}"/>' for i, f in enumerate(flipped))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", f'<model {NS}><metadata name="Designer">robin</metadata><resources/><build>{its}</build></model>')
        z.writestr("Metadata/model_settings.config", f'<config>{obj}<plate><metadata key="plater_id" value="1"/>{on}</plate></config>')
        z.writestr("Metadata/project_settings.config", json.dumps({"print_host": "10.0.0.7", "printhost_apikey": "abc", "wall_loops": "5", "filament_type": ["PETG"]}))
        z.writestr("Metadata/plate_1.gcode", "G1 X1")
        z.writestr("Metadata/slice_info.config", "<config/>")
        z.writestr("Auxiliaries/Model Pictures/me.jpg", b"jpg")
    return out.getvalue()


def sliced(*names):
    return plate() + "".join(f"; printing object {n}.stl id:{i} copy 0\n" for i, n in enumerate(names)).encode()


def test_left_and_right_in_a_3mf(tmp_path):
    f = tmp_path / "a.3mf"
    f.write_bytes(project_3mf(False, True, True))
    assert threemf.read(f) == [{"side": 3}] and threemf.pieces(f) == [{"side": [1, 2]}]
    f.write_bytes(b"no zip")
    assert threemf.pieces(f) == []


def test_a_clean_copy_of_a_3mf(tmp_path):
    a, b = tmp_path / "a.3mf", tmp_path / "b.3mf"
    a.write_bytes(project_3mf(True))
    with open(b, "wb") as f:
        threemf.clean(a, f)
    z = zipfile.ZipFile(b)
    assert sorted(z.namelist()) == ["3D/3dmodel.model", "Metadata/model_settings.config", "Metadata/project_settings.config"]
    text = "".join(z.read(n).decode() for n in z.namelist())
    assert not any(w in text for w in ("robin", "10.0.0.7", "abc", "Users")) and 'value="side.stl"' in text and NS in text
    assert json.loads(z.read("Metadata/project_settings.config")) == {"wall_loops": "5", "filament_type": ["PETG"]}
    assert threemf.pieces(b) == [{"side": [0, 1]}]


@pytest.fixture
def boat(send_rig):
    send_rig.pid = new(send_rig, "Boat")
    add_zip(send_rig, send_rig.pid, {"one/Plate 1.gcode": sliced("side", "side", "keel"), "two/Plate 2.gcode": sliced("side", "keel", "keel"), "one/Plate 1.3mf": project_3mf(False, True),
                                     "parts/side.stl": box(40, 30, 5), "parts/keel.stl": b"solid C:\\Users\\robin\\keel\n" + box(9, 9, 9, True).split(b"\n", 1)[1], "parts/spare.stl": box(5, 5, 5),
                                     "parts/Secret thing.stl": box(6, 6, 6),
                                     "README.md": b"# Boat\n| Part | Walls |\n|---|---|\n| side | 5 |\n| keel | 3 |\n", "diary.md": b"My printer is at 192.168.1.20, call 555 123 4567.", "more.md": b"About the secret_thing."})
    for stage, text in ((None, "For everyone"), ("one", "Use the smooth plate"), ("two", "private")):
        send_rig.app.post(f"/api/projects/{send_rig.pid}/note", json={"stage": stage, "text": text}).raise_for_status()
    return send_rig


def fetch(rig, **pick):
    r = rig.app.post(f"/api/projects/{rig.pid}/share", json=pick)
    if r.is_error:
        return r
    return zipfile.ZipFile(io.BytesIO(rig.app.get(r.json()["path"]).raise_for_status().content))


def test_out_and_in_again(boat):
    s = boat.app.get(f"/api/projects/{boat.pid}/share").json()
    docs, notes = ({x["title"]: x for x in s[k]} for k in ("docs", "notes"))
    assert s["models"]["count"] == 4 and s["bases"]["count"] == 1 and s["plates"] == 2 and not any(x["word"] for x in s["docs"])
    assert docs["Diary"]["hints"] == ["a network address", "a phone number"] and docs["README"]["hints"] == []
    z = fetch(boat, models=True, bases=True, plates=True, docs=[docs["README"]["id"]], notes=["*", "/one"])
    assert sorted(z.namelist()) == ["3MF files/one/Plate 1.3mf", "Guides/README.md", "READ ME FIRST.txt", "STL files/parts/Secret thing.stl", "STL files/parts/keel.stl", "STL files/parts/side.stl",
                                    "STL files/parts/spare.stl", "monstermate.json"] and z.testzip() is None
    all_ = b"".join(z.read(n) for n in z.namelist())
    assert not any(w in all_ for w in (b"robin", b"192.168", b"private", b"G1 X", b"kobra-s1", b"printed"))
    # somebody else adds it
    there = new(boat, "boat-project")
    add_zip(boat, there, z.fp.getvalue()).raise_for_status()
    p = look(boat, there)
    assert p["name"] == "Boat" and p["note"]["text"] == "For everyone" and p["files"] == 0 and p["plan"]["notes"] == {"one": "Use the smooth plate"}
    assert sorted((m["folder"], m["name"]) for m in p["models"]) == [("parts", "Secret thing.stl"), ("parts", "keel.stl"), ("parts", "side.stl"), ("parts", "spare.stl")]
    assert [(b["folder"], b["name"]) for b in p["bases"]] == [("one", "Plate 1.3mf")] and [d["name"] for d in p["docs"]] == ["README.md"]
    assert [(x["stage"], x["title"], [(y["name"], y["count"], y["mirrored"]) for y in x["parts"]]) for x in p["plan"]["plates"]] == [
        ("one", "Plate 1", [("keel", 1, None), ("side", 2, None)]), ("two", "Plate 2", [("keel", 2, None), ("side", 1, None)])]      # this 3MF has no keel, so it isn't taken at its word
    b = {f["name"]: f["guide"] for f in boat.app.get(f"/api/projects/{there}/batch", params={"folder": "parts"}).json()["files"]}
    assert b["side"]["values"]["count"] == 3 and b["side"]["values"]["walls"] == 5 and b["keel"]["values"]["count"] == 3 and b["side"]["values"]["material"] == "PETG"
    assert b["spare"]["skip"] == b["Secret thing"]["skip"] == "spare" and b["side"]["from"]["count"] == "plates"
    # shared again it's still the same project, and a second time in brings nothing new
    boat.pid = there
    again = fetch(boat, models=True, bases=True, docs=[], plates=True)
    assert len(again.namelist()) == 7
    add_zip(boat, there, z.fp.getvalue()).raise_for_status()
    assert look(boat, there)["work"]["added"] == 0


def test_mirrored_parts_are_counted_from_the_3mf(boat):
    add_zip(boat, boat.pid, {"three/Sides.gcode": sliced("side", "side", "side"), "three/Sides.3mf": project_3mf(False, True, True)})
    plates = json.loads(fetch(boat, plates=True).read("monstermate.json"))["plates"]
    assert next(x for x in plates if x["title"] == "Sides")["parts"] == [{"name": "side", "count": 3, "mirrored": 2}]


def test_a_left_and_a_right_plate(boat):
    """Two plates with one "side" each, one of them mirrored: the total is right, wherever each one went."""
    two = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(project_3mf(False, True))) as a, zipfile.ZipFile(two, "w") as z:
        for n in a.namelist():
            raw = a.read(n)
            if n.endswith("model_settings.config"):
                raw = raw.replace(b"</model_instance><model_instance>", b"</model_instance></plate><plate><model_instance>")
            z.writestr(n, raw)
    add_zip(boat, boat.pid, {"three/Left.gcode": sliced("side"), "three/Right.gcode": sliced("side"), "three/Sides.3mf": two.getvalue()})
    plates = json.loads(fetch(boat, plates=True).read("monstermate.json"))["plates"]
    assert sorted(x["parts"][0]["mirrored"] for x in plates if x["stage"] == "three") == [0, 1]


def test_mirrored_from_the_guide(boat):
    """The list knows two sides, not that one is mirrored. The guide does: that's one of each, not three."""
    pid = new(boat)
    plan = {"monstermate": 1, "plates": [{"title": "A", "material": "PETG", "parts": [{"name": "side", "count": 2, "mirrored": None}]}]}
    add_zip(boat, pid, {"monstermate.json": json.dumps(plan).encode(), "STL files/side.stl": box(5, 5, 5), "Guides/a.md": b"| Part | Copies |\n|---|---|\n| side | 1 as is + 1 mirrored |\n"}).raise_for_status()
    v = boat.app.get(f"/api/projects/{pid}/batch", params={"folder": ""}).json()["files"][0]["guide"]["values"]
    assert (v["count"], v["mirrored"]) == (1, 1)


def test_words_that_never_go_out(boat):
    s = boat.app.post(f"/api/projects/{boat.pid}/share/words", json={"words": [" secret thing ", "ROBIN", "", "secret thing"]}).json()
    assert s["words"] == ["secret thing", "ROBIN"] and s["plates"] == 2 and s["plates_kept"] == 0 and s["models"]["count"] == 2 and {x["title"]: x["word"] for x in s["models"]["kept"]} == {"Secret thing": "secret thing", "keel": "ROBIN"}
    assert s["bases"]["count"] == 0 and {x["title"]: x["word"] for x in s["docs"]} == {"README": None, "Diary": None, "More": "secret thing"}
    z = fetch(boat, models=True, bases=True, plates=True, docs=[x["id"] for x in s["docs"]], notes=[x["id"] for x in s["notes"]])           # ticked all the same
    assert sorted(z.namelist()) == ["Guides/README.md", "Guides/diary.md", "READ ME FIRST.txt", "STL files/parts/side.stl", "STL files/parts/spare.stl", "monstermate.json"]
    assert not any(w in b"".join(z.read(n) for n in z.namelist()).lower() for w in (b"secret", b"robin"))
    s = boat.app.post(f"/api/projects/{boat.pid}/share/words", json={"words": ["Plate-2"]}).json()
    assert (s["plates"], s["plates_kept"]) == (1, 1) and len(json.loads(fetch(boat, plates=True).read("monstermate.json"))["plates"]) == 1
    boat.app.post(f"/api/projects/{boat.pid}/share/words", json={"words": ["boat"]}).raise_for_status()
    r = boat.app.post(f"/api/projects/{boat.pid}/share", json={"models": True})
    assert boat.app.get(r.json()["path"]).status_code == 409                                  # the project itself is called that
    assert fetch(boat).status_code == 409 and boat.app.get("/api/share/nope/x.zip").status_code == 409


def test_a_rigged_list(boat):
    """Anyone can write one of these zips."""
    bad = {"monstermate": 1, "name": "x" * 999, "note": 5, "notes": ["a"], "plates": [5, {"title": {"a": 1}, "parts": [{"name": "side", "count": 10 ** 9}, {"name": "side", "count": 2, "mirrored": 9}, {"count": 1}]}] + [{}] * 5000}
    pid = new(boat)
    add_zip(boat, pid, {"monstermate.json": json.dumps(bad).encode(), "STL files/side.stl": box(5, 5, 5)}).raise_for_status()
    p = look(boat, pid)
    assert len(p["name"]) == 80 and p["note"] is None and len(p["plan"]["plates"]) <= 2000
    assert p["plan"]["plates"][0] == {"stage": "", "title": "", "material": "", "parts": [{"name": "side", "count": 2, "mirrored": None}]}
    pid = new(boat)                                                                            # unpacked by a computer, and zipped again
    add_zip(boat, pid, {"Boat/monstermate.json": json.dumps({"monstermate": 1, "name": "Boat"}).encode(), "Boat/STL files/a/side.stl": box(5, 5, 5)}).raise_for_status()
    assert look(boat, pid)["name"] == "Boat" and [(m["folder"], m["name"]) for m in look(boat, pid)["models"]] == [("a", "side.stl")]
    for raw in (b"[]", b"{", json.dumps({"monstermate": 2}).encode()):                        # not ours: then it's any other zip
        pid = new(boat)
        add_zip(boat, pid, {"monstermate.json": raw, "STL files/side.stl": box(5, 5, 5)}).raise_for_status()
        assert look(boat, pid)["plan"] is None and len(look(boat, pid)["models"]) == 1
    r = add_zip(boat, pid, {"monstermate.json": json.dumps({"monstermate": 1}).encode(), "STL files/../../up.stl": box(5, 5, 5)}, wait=False)
    assert r.status_code == 409
    assert share.place(("STL files", "a", "b.stl")) == ("a", "b.stl") and share.place(("STL files",)) == ("STL files",)
    assert list(items(boat, boat.pid)) == ["one", "two"]
