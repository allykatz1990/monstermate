"""Batches: reading the guides, laying parts out on beds, and slicing one plate after the other."""
import json
import pathlib
import shutil
import struct
import subprocess
import sys

import pytest
from conftest import wait_for
from test_projects import items, look, new, plate

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from app import batch, guide                         # noqa: E402

GUIDE = """# Lamp
## What to print
No supports on any of them. ASA for all of it. 4 walls, 25% infill.

| File | Lies on the bed | Hours | For |
|---|---|---|---|
| `try_me` | flat | 1.5 | **Print this first.** To see if it fits |
| `foot` | plate down | 3 | 40% infill, 6 walls |
| `foot_left`, `foot_right` | flat | 2 | |
| `gauge` | flat | 0.3 | Optional. Checks the screws |

Don't print `old_foot` or `proto_*`, they're from the first version.

## Lens
| Part | Material | Qty | Supports |
|---|---|---|---|
| lens | PETG | 2 | yes |
"""


def box(x, y, z, text=False) -> bytes:
    """An STL of a plain box, binary or as text, not standing at 0, 0."""
    c = [(7 + (i & 1) * x, -3 + (i >> 1 & 1) * y, 2 + (i >> 2) * z) for i in range(8)]
    t = [(c[a], c[b], c[d]) for a, b, d in ((0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5))]
    if text:
        return ("solid box\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {p[0]} {p[1]} {p[2]}\n" for p in tri) + "endloop\nendfacet\n" for tri in t) + "endsolid\n").encode()
    return bytes(80) + struct.pack("<I", 12) + b"".join(struct.pack("<12fH", 0, 0, 0, *tri[0], *tri[1], *tri[2], 0) for tri in t)


# --- without the app ------------------------------------------------------------------------

def test_reading_a_guide():
    names = ["try_me", "foot", "foot_left", "foot_right", "gauge", "old_foot", "proto_1", "lens", "stranger", "clip_x4", "strap_print_2"]
    g = guide.read([("README.md", GUIDE)], names)
    assert g["try_me"]["values"] == {"material": "ASA", "walls": 4, "infill_pct": 25, "supports": False} and g["try_me"]["first"] and g["try_me"]["lies"] == "flat"
    assert "1.5" not in g["try_me"]["note"]                                                  # the hours are not a remark
    assert (g["foot"]["values"]["walls"], g["foot"]["values"]["infill_pct"], g["foot"]["from"]["walls"], g["foot"]["from"]["material"]) == (6, 40, "row", "all")
    assert g["foot_left"]["values"]["walls"] == g["foot_right"]["values"]["walls"] == 4
    assert g["gauge"]["skip"] == "optional" and g["old_foot"]["skip"] == g["proto_1"]["skip"] == "dont"
    assert g["lens"]["values"]["material"] == "PETG" and g["lens"]["values"]["count"] == 2 and g["lens"]["values"]["supports"] is True
    assert "stranger" not in g and "clip_x4" not in g and g["strap_print_2"]["values"] == {"count": 2} and guide.read([], ["stranger"]) == {}
    order = sorted((n for n in g if not g[n]["skip"]), key=lambda n: g[n]["order"])
    assert order[:4] == ["try_me", "foot", "foot_left", "foot_right"]
    # a guide without a table, and nonsense that must not become a setting
    g = guide.read([("a.md", "Every part is PETG, 5 walls, 40% infill, no supports.")], ["a", "b"])
    assert g["a"]["values"] == g["b"]["values"] == {"material": "PETG", "walls": 5, "infill_pct": 40, "supports": False}
    g = guide.read([("a.md", "| File | Walls | Infill |\n|---|---|---|\n| a | 900 | 400% |\n| b | <script> | |")], ["a", "b"])
    assert "walls" not in g["a"]["values"] and "infill_pct" not in g["a"]["values"]


def test_mirrored_parts_and_folders_in_a_guide():
    """A boat's guide: one line for each folder, counts in running text, and left and right from one file."""
    text = """## Printing
- **PETG, 0.2 mm layers, no supports.**
- Hulls: 5 walls, 15% infill. Everything else: 3 walls.
- The pipe comes out in `hull_2`, 4 in ahead of the joint.

| Folder | What | Files |
|---|---|---|
| `1-hulls` | Print 3 of each `hull_`. `lid`: 2 | 4 |
| `2-deck` | `_center`: 1 each. `deck_side`: 1 as is (left) + 1 mirrored (right). `post` 2 + 2 mirrored, `rail` 15 | 5 |
| `3-seats` | 2 of each | 2 |
| `4-more` | 1 of each, except the pads, 2 each | 2 |
"""
    folders = ["1-hulls", "2-deck", "3-seats", "4-more"]
    of = lambda folder, *names: {n: x["values"] for n, x in guide.read([("README.md", text)], list(names), folder, folders).items()}
    same = {"material": "PETG", "layer_height": .2, "supports": False, "infill_pct": 15}                  # two numbers of walls: neither is taken
    assert of("1-hulls", "hull_1", "hull_2", "lid", "pipe") == {"hull_1": {**same, "count": 3}, "hull_2": {**same, "count": 3}, "lid": {**same, "count": 2}, "pipe": same}
    assert of("2-deck", "deck_center", "deck_side", "post", "rail") == {"deck_center": {**same, "count": 1}, "deck_side": {**same, "count": 1, "mirrored": 1},
                                                                       "post": {**same, "count": 2, "mirrored": 2}, "rail": {**same, "count": 15}}
    assert of("3-seats", "chair", "bench") == {"chair": {**same, "count": 2}, "bench": {**same, "count": 2}} and of("4-more", "pad") == {"pad": same}
    table = "| File | Per hull | How |\n|---|---|---|\n| side.stl | 10 | 5 as is + 5 mirrored |\n| top.stl | 4 | half mirrored |\n| keel.stl | 2 | |"
    got = guide.read([("a.md", table)], ["side", "top", "keel"])
    assert [(got[n]["values"].get("count"), got[n]["values"].get("mirrored")) for n in ("side", "top", "keel")] == [(5, 5), (2, 2), (2, None)]


def test_the_outline_of_a_part(tmp_path):
    for i, text in enumerate((False, True)):
        f = tmp_path / f"{i}.stl"
        f.write_bytes(box(30, 12.4, 5, text))
        size, rows = batch._shape(str(f), 0)
        assert size == (30.0, 12.4, 5.0) and len(rows) == 13 and set(rows) == {(0, 30)}
    f.write_bytes(b"solid nothing")
    assert batch._shape(str(f), 1) is None


def lay(parts, bed=None, gap=5, edge=1):
    """layout.js, run the way the page runs it."""
    if not shutil.which("node"):
        pytest.skip("needs node")
    todo = json.dumps([[{"count": 1, "group": "ASA", "first": False, "pack": True, **p} for p in parts], bed or {"size": [250, 250, 250]}, gap, edge])
    r = subprocess.run(["node", "-e", f"console.log(JSON.stringify(require('./app/static/layout.js').pack(...{todo})))"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert not r.returncode, r.stderr
    return json.loads(r.stdout)


def slab(name, w, h, **more):
    return {"id": name, "size": [w, h, 5], "rows": [[0, w]] * h, **more}


def cells(p, grow=0):
    return {(p["x"] + x, p["y"] + y) for y, line in enumerate(p["runs"]) for i in range(0, len(line), 2) for x in range(line[i] - grow, line[i + 1] + grow)}


def test_as_few_beds_as_fit():
    r = lay([slab("a", 240, 100), slab("b", 100, 240), slab("c", 40, 30, count=3), slab("big", 300, 20), slab("tight", 250, 249)])
    assert r["out"] == ["big"] and len(r["beds"]) == 2                                      # "b" is spun to lie beside "a"
    tight = next(b for b in r["beds"] if b["parts"][0]["id"] == "tight")
    assert [p["id"] for p in tight["parts"]] == ["tight"] and (tight["parts"][0]["x"], tight["parts"][0]["y"]) == (0, 0)
    full = next(b for b in r["beds"] if b is not tight)["parts"]
    assert sorted(p["id"] for p in full) == ["a", "b", "c", "c", "c"] and {p["spin"] % 90 for p in full} == {0}
    for i, p in enumerate(full):
        assert all(1 <= x < 249 and 1 <= y < 249 for x, y in cells(p))
        for q in full[i + 1:]:
            assert not cells(p, 4) & cells(q)
    # on its own when it isn't ticked, its copies together; materials apart; test pieces first
    r = lay([slab("a", 50, 50, pack=False, count=2), slab("b", 50, 50), slab("c", 50, 50, group="PETG"), slab("t", 20, 20, first=True)])
    assert [[p["id"] for p in b["parts"]] for b in r["beds"]] == [["t"], ["b"], ["a", "a"], ["c"]]
    # a mirrored one is the mirror image, and stays with its twin when it isn't ticked
    steps = {"id": "s", "size": [30, 20, 5], "rows": [[0, 30]] * 10 + [[0, 10]] * 10}
    [b] = lay([{**steps, "mirrored": 1, "pack": False}])["beds"]
    left, right = (next(p for p in b["parts"] if p["mirror"] is m) for m in (False, True))
    shape = lambda p: {(x - p["x"], y - p["y"]) for x, y in cells(p)}
    turned = lambda s: {(19 - y, x) for x, y in s} if max(x for x, _ in s) > 19 else {(29 - y, x) for x, y in s}
    ways = [shape(left)]
    for _ in range(3):
        ways.append(turned(ways[-1]))
    assert len(b["parts"]) == 2 and shape(right) not in ways
    # nothing is put inside a ring, and nothing where the printer can't print
    ring = {"id": "ring", "size": [200, 200, 5], "rows": [[0, 200]] * 20 + [[0, 20, 180, 200]] * 160 + [[0, 200]] * 20}
    assert len(lay([ring, slab("in", 100, 100)])["beds"]) == 2
    corner = {"size": [100, 100, 100], "low": [-50, -50], "exclude": [[[-50, -50], [0, -50], [0, 50], [-50, 50]]]}
    [b] = lay([slab("a", 40, 40)], corner)["beds"]
    assert b["parts"][0]["x"] >= 50
    round_ = {"size": [100, 100, 100], "low": [-50, -50], "shape": [[0, -50], [50, 0], [0, 50], [-50, 0]]}
    assert lay([slab("a", 80, 80)], round_)["out"] == ["a"] and not lay([slab("a", 40, 40)], round_)["out"]


# --- with the app --------------------------------------------------------------------------------

@pytest.fixture
def lamp(send_rig):
    send_rig.pid = new(send_rig, "Lamp")
    for name, data in {"README.md": GUIDE.encode(), "try_me.stl": box(20, 20, 5), "foot.stl": box(100, 50, 20), "old_foot.stl": box(9, 9, 9), "lens.stl": box(30, 30, 2, True), "odd.stl": b"solid"}.items():
        send_rig.app.put(f"/api/projects/{send_rig.pid}/file", params={"path": name}, content=data).raise_for_status()
    send_rig.b = send_rig.app.get(f"/api/projects/{send_rig.pid}/batch").json()
    send_rig.ids = {f["name"]: f["id"] for f in send_rig.b["files"]}
    return send_rig


KOBRA = "Anycubic Kobra S1 0.4 nozzle"


def order(rig, *plates, **more):
    return {"machine": KOBRA, "stage": "Batch 1", "plates": [{"material": m, "filament": f"My {m}", "process": "0.20mm Standard", "parts": [
        {"id": rig.ids[n], "at": [{"x": 10 + 50 * i, "y": 10, "spin": 90, "mirror": i == 2} for i in range(c)], "walls": 6, "infill_pct": None, "supports": False} for n, c in parts.items()]} for m, parts in plates], **more}


def go(rig, body, pid=None):
    return rig.app.post(f"/api/projects/{pid or rig.pid}/batch", json=body)


def ended(rig):
    return wait_for(lambda: (b := look(rig, rig.pid)["batch"]) and not b["busy"] and b, what="the batch")


def test_what_the_page_gets(lamp):
    assert [f["name"] for f in lamp.b["files"]][:3] == ["try_me", "foot", "lens"] and lamp.b["docs"] == ["README.md"] and lamp.b["also"] == []
    by = {f["name"]: f for f in lamp.b["files"]}
    assert by["foot"]["size"] == [100, 50, 20] and len(by["foot"]["rows"]) == 50 and by["old_foot"]["guide"]["skip"] == "dont" and by["odd"]["size"] is None and by["odd"]["guide"] is None
    p = lamp.app.get("/api/slicer/profiles").json()
    assert p["machine"][0]["bed"] == [250, 250, 250] and p["picks"] == {} and look(lamp, lamp.pid)["batch"] is None
    r = lamp.app.put("/api/slicer/profiles", params={"name": "petg.json"}, content=b'{"name": "petg boat"}')
    assert r.json()["added"] == [{"kind": "filament", "name": "petg boat"}]


def test_a_batch_is_sliced_plate_by_plate(lamp):
    lamp.app.put(f"/api/projects/{lamp.pid}/file", params={"path": "Batch 1/old.gcode"}, content=plate("old")).raise_for_status()
    r = go(lamp, order(lamp, ("ASA", {"try_me": 1}), ("ASA", {"foot": 2, "try_me": 1}), ("PETG", {"lens": 3})))
    assert r.is_success, r.text
    assert go(lamp, order(lamp, ("ASA", {"foot": 1}))).status_code == 409                     # one batch at a time
    b = ended(lamp)
    assert [(p["status"], p["title"], p["seconds"], p["grams"]) for p in b["plates"]] == [
        ("done", "Plate 1 try_me", 9000, 12.5), ("done", "Plate 2 foot, try_me", 9000, 12.5), ("done", "Plate 3 lens", 9000, 12.5)]
    got = {i["title"]: i for i in items(lamp, lamp.pid)["Batch 1"]}
    assert set(got) == {"old", "Plate 1 try_me", "Plate 2 foot, try_me", "Plate 3 lens"} and not any(i["printed"] for i in got.values())
    assert [(x["name"], x["count"], x["stls"]) for x in got["Plate 2 foot, try_me"]["parts"]] == [("foot", 2, [lamp.ids["foot"]]), ("try_me", 1, [lamp.ids["try_me"]])]
    sent = lamp.add.get("/fake/sliced").json()
    assert [s["filament"] for s in sent] == ["My ASA", "My ASA", "My PETG"] and all(not s["while"] and s["remember"] is False and s["machine"] == KOBRA for s in sent)
    assert all(s["options"] == {} for s in sent)                                              # no temperature picked: it's the profile's
    assert lamp.app.get("/api/slicer/temperature", params={"machine": KOBRA, "filament": "My PETG"}).json() == {"nozzle": 240}
    assert sent[1]["plate"]["parts"][0] == {"at": [{"x": 10, "y": 10, "spin": 90}, {"x": 60, "y": 10, "spin": 90}], "settings": {"walls": 6, "supports": False}}
    assert [a.get("mirror", False) for a in sent[2]["plate"]["parts"][0]["at"]] == [False, False, True]
    assert not lamp.add.get("/fake/sent").json()["sent"]                                      # nothing went to a printer
    picks = lamp.app.get("/api/slicer/profiles").json()["picks"]
    assert picks["last"] == KOBRA and picks[KOBRA]["PETG"] == {"filament": "My PETG", "process": "0.20mm Standard"}
    lamp.app.post(f"/api/projects/{lamp.pid}/batch/hide", json={}).raise_for_status()
    assert look(lamp, lamp.pid)["batch"] is None and len(items(lamp, lamp.pid)["Batch 1"]) == 4


def test_a_plate_that_fails_and_trying_again(lamp):
    lamp.add.post("/fake/set", json={"fails": "foot"})
    go(lamp, order(lamp, ("ASA", {"foot": 1}), ("PETG", {"lens": 1}))).raise_for_status()
    b = ended(lamp)
    assert [p["status"] for p in b["plates"]] == ["failed", "done"] and b["plates"][0]["error"] == "A part hangs off the bed"
    lamp.add.post("/fake/set", json={"fails": ""})
    lamp.app.post(f"/api/projects/{lamp.pid}/batch/again", json={}).raise_for_status()
    assert [p["status"] for p in ended(lamp)["plates"]] == ["done", "done"] and len(lamp.add.get("/fake/sliced").json()) == 3


def test_stopping_and_a_restart(lamp):
    lamp.add.post("/fake/set", json={"slices": 40})
    go(lamp, order(lamp, *[("ASA", {"foot": 1})] * 3)).raise_for_status()
    states = lambda: [p["status"] for p in look(lamp, lamp.pid)["batch"]["plates"]]
    wait_for(lambda: states()[0] == "slicing", what="the first plate")
    lamp.stop("app", hard=True)                                                              # the power goes
    lamp.start_app()
    assert states() == ["slicing", "waiting", "waiting"]
    lamp.app.post(f"/api/projects/{lamp.pid}/batch/stop", json={}).raise_for_status()
    assert [p["status"] for p in ended(lamp)["plates"]] == ["done", "stopped", "stopped"]
    assert len(lamp.add.get("/fake/sliced").json()) == 1                                     # the first one wasn't sent twice
    lamp.app.post(f"/api/projects/{lamp.pid}/delete", json={}).raise_for_status()
    assert json.loads((lamp.data / "batches.json").read_text())["batches"] == {}


def test_it_waits_for_pi_slicer(lamp):
    lamp.stop("addons", hard=True)
    assert go(lamp, order(lamp, ("ASA", {"foot": 1}))).status_code >= 400                     # the profiles can't be checked
    from conftest import ADD, PRN
    lamp.spawn("addons", "tests/fake_addons.py", str(ADD), f"http://127.0.0.1:{PRN}")
    wait_for(lambda: lamp.add.get("/api/v1/spool").is_success, what="Pi Slicer")
    lamp.add.post("/fake/set", json={"slices": 10 ** 6})
    wait_for(lambda: go(lamp, order(lamp, ("ASA", {"foot": 1}))).is_success, what="the start")
    lamp.stop("addons", hard=True)
    assert "goes on by itself" in wait_for(lambda: look(lamp, lamp.pid)["batch"]["trouble"], what="a word about it") and look(lamp, lamp.pid)["batch"]["busy"]


def test_batches_that_are_refused(lamp):
    ok = ("ASA", {"foot": 1})
    swapped, gone, far, text, hot = (order(lamp, ok) for _ in range(5))
    swapped["plates"][0]["filament"] = "My PETG"
    gone["plates"][0]["parts"][0]["id"] = "nope"
    far["plates"][0]["parts"][0]["at"][0]["x"] = -4
    text["plates"][0]["parts"][0]["walls"] = "many"
    hot["plates"][0]["nozzle"] = 2450
    for body, words in ((hot, "between 150 and 350"), (swapped, "made of ASA"), (gone, "isn't in the project"), (far, "can't be read"), (text, "Walls has to be"), ({}, "can't be read"), (order(lamp), "1 to 200"),
                        (order(lamp, ok, machine="Other"), "doesn't have this printer")):
        r = go(lamp, body)
        assert r.status_code == 409 and words in r.json()["detail"], r.text
    lamp.add.post("/fake/set", json={"old": True})
    assert "0.5.0" in go(lamp, order(lamp, ok)).json()["detail"]
    lamp.add.post("/fake/set", json={"old": False})
    assert go(lamp, order(lamp, ok, stage="../../up")).is_success and ended(lamp)["plates"][0]["status"] == "done"
    assert list(items(lamp, lamp.pid)) == [look(lamp, lamp.pid)["batch"]["stage"]] and not (lamp.data.parent / "up").exists()
    assert go(lamp, order(lamp, ok), pid="nobody").status_code >= 400
