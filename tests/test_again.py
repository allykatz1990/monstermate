"""When files came in, slicing one plate again in its place, and Pi Slicer's files going into a project."""
import datetime
import json

import pytest
from conftest import wait_for
from test_batch import KOBRA, box, ended, go
from test_projects import items, look, new
from test_share import sliced

WAS = b"; printer_settings_id = My printer\r\n; print_settings_id = 0.20mm Standard\r\n; filament_settings_id = \"My PETG\";\"My ASA\"\r\n; nozzle_temperature = 240,260\r\n"


@pytest.fixture
def boat(send_rig):
    send_rig.pid = pid = new(send_rig, "Boat")
    put(send_rig, "Batch 1/Plate 13.gcode", sliced("stern", "lid") + WAS)
    put(send_rig, "Batch 1/Plate 14.gcode", sliced("lid"))
    for n in ("stern", "lid"):
        put(send_rig, f"{n}.stl", box(30, 30, 5))
    send_rig.ids = {m["title"]: m["id"] for m in look(send_rig, pid)["models"]}
    send_rig.old = items(send_rig, pid)["Batch 1"][0]
    return send_rig


def put(rig, path, data):
    return rig.app.put(f"/api/projects/{rig.pid}/file", params={"path": path}, content=data).raise_for_status().json()["what"]


def text(rig, fid):
    return rig.app.get(f"/api/projects/{rig.pid}/files/{fid}/gcode").content


def order(rig, **more):
    parts = [{"id": rig.ids[n], "at": [{"x": 10, "y": 10 + 50 * i, "spin": 0}], **own} for i, (n, own) in enumerate((("stern", {"walls": 6}), ("lid", {"supports": True})))]
    return {"machine": KOBRA, "again": rig.old["id"], "plates": [{"material": "PETG", "filament": "My PETG", "process": "0.20mm Standard", "parts": parts}], **more}


def test_when_a_file_came_in(boat):
    m = {x["title"]: x for x in look(boat, boat.pid)["models"]}["stern"]
    assert not m["replaced"] and abs(datetime.datetime.fromisoformat(m["added"]) - datetime.datetime.now().astimezone()).total_seconds() < 60
    same, other = box(30, 30, 5), box(30, 31, 5)
    assert len(same) == len(other)                                       # a part that was only reshaped is as big as before
    sent = [{"path": "stern.stl", "size": len(other)}, {"path": "Batch 1/Plate 14.gcode", "size": len(sliced("lid"))}]
    assert [x["skip"] for x in boat.app.post(f"/api/projects/{boat.pid}/plan", json=sent).json()] == [False, True]
    assert [put(boat, "stern.stl", x) for x in (same, other, other)] == ["same", "replaced", "same"]
    d = look(boat, boat.pid)
    assert {x["title"]: x["replaced"] for x in d["models"]} == {"stern": True, "lid": False} and [x["id"] for x in d["models"] if x["title"] == "stern"] == [m["id"]]
    assert put(boat, "notes.md", b"# One") == "new" and put(boat, "notes.md", b"# Two") == "replaced" and look(boat, boat.pid)["docs"][0]["replaced"]
    assert put(boat, "Batch 1/Plate 14.gcode", sliced("lid", "lid")) == "replaced" and [f["replaced"] for f in items(boat, boat.pid)["Batch 1"]] == [False, True]


def test_a_plate_is_sliced_again_in_its_place(boat):
    fid = boat.old["id"]
    boat.app.post(f"/api/projects/{boat.pid}/files/{fid}/name", json={"title": "The stern"}).raise_for_status()
    other = items(boat, boat.pid)["Batch 1"][0]
    asked = {"plate": fid, "parts": ",".join(boat.ids.values())}
    b = boat.app.get(f"/api/projects/{boat.pid}/batch", params=asked).raise_for_status().json()
    assert sorted(f["name"] for f in b["files"]) == ["lid", "stern"] and b["was"] == {"machine": "My printer", "process": "0.20mm Standard", "filament": "My PETG", "nozzle": 240, "picked": None} and not b["printing"]
    before = text(boat, fid)
    put(boat, "guide.md", b"| Part | Walls | Infill |\n|---|---|---|\n| stern | 9 | 80% |\n")
    own = lambda: {k for f in boat.app.get(f"/api/projects/{boat.pid}/batch", params=asked).json()["files"] for k in (f["guide"] or {"values": {}})["values"]}
    assert not own() & {"walls", "infill_pct"}                           # a guide for the whole project leaves it to the profile
    put(boat, "Batch 1/guide.md", b"| Part | Walls | Infill |\n|---|---|---|\n| stern | 9 | 80% |\n")
    assert own() >= {"walls", "infill_pct"}                              # the guide of its own batch counts
    boat.add.post("/fake/set", json={"fails": "stern"})                  # it fails: nothing is lost
    hot = order(boat)
    hot["plates"][0]["nozzle"] = 250
    go(boat, hot).raise_for_status()
    got = ended(boat)
    assert got["again"] and got["plates"][0]["status"] == "failed" and got["plates"][0]["title"] == "The stern" and text(boat, fid) == before
    boat.add.post("/fake/set", json={"fails": "", "slices": 15})
    boat.app.post(f"/api/projects/{boat.pid}/batch/again", json={}).raise_for_status()
    wait_for(lambda: look(boat, boat.pid)["batch"]["plates"][0]["status"] == "slicing", what="the slicing")
    assert text(boat, fid) == before                                     # and while it slices the old one is still there
    assert ended(boat)["plates"][0]["status"] == "done"
    assert [s["options"] for s in boat.add.get("/fake/sliced").json()] == [{"nozzle_temp": 250}] * 2       # also when it's tried again
    assert boat.app.get(f"/api/projects/{boat.pid}/batch", params=asked).json()["was"]["picked"] == 250
    sets = lambda: {f["name"]: {k: v for k, v in f["guide"]["values"].items() if k in ("walls", "infill_pct", "supports")} for f in boat.app.get(f"/api/projects/{boat.pid}/batch", params=asked).json()["files"]}
    assert sets() == {"stern": {"walls": 6}, "lid": {"supports": True}}      # like last time, whatever the project's guide says
    now = items(boat, boat.pid)["Batch 1"]
    assert len(now) == 2 and [x["title"] for x in now if x["id"] == fid] == ["The stern"] and other["title"] in [x["title"] for x in now]
    mine = next(x for x in now if x["id"] == fid)
    assert mine["replaced"] and mine["name"] == "Plate 13.gcode" and mine["seconds"] == 9000 and not mine["printed"] and text(boat, fid) != before
    assert not boat.add.get("/fake/sent").json()["sent"]


def test_what_cannot_take_a_plates_place(boat):
    two = order(boat)
    two["plates"] *= 2
    assert "don't fit on one plate" in go(boat, two).json()["detail"]
    assert go(boat, order(boat, again="nope")).status_code >= 400
    name = "batch-1_stern.gcode"                                         # as if it had been sent from here
    f = boat.data / "projects" / boat.pid / "project.json"
    boat.stop("app")
    p = json.loads(f.read_text()); p["files"][boat.old["id"]]["remote"] = name; f.write_text(json.dumps(p))
    boat.start_app()
    boat.printing(3, file=name)
    wait_for(lambda: boat.app.get(f"/api/projects/{boat.pid}/batch", params={"plate": boat.old["id"], "parts": ""}).json()["printing"], what="the print")
    r = go(boat, order(boat))
    assert r.status_code == 409 and "printing right now" in r.json()["detail"]
    r = boat.app.post("/api/files/job1/project", json={"project": boat.pid, "plate": boat.old["id"]})
    assert r.status_code == 409 and "printing right now" in r.json()["detail"]


def test_pi_slicers_file_goes_into_a_project(boat):
    take = lambda **body: boat.app.post("/api/files/job1/project", json={"project": boat.pid, **body})
    r = take(stage="Batch 2")
    assert r.is_success, r.text
    assert r.json()["title"] == "box_x1" and [x["name"] for x in items(boat, boat.pid)["Batch 2"]] == ["box_x1.gcode"]
    assert take(stage="Batch 2").status_code == 409 and take(stage="../../up").is_success and not (boat.data.parent / "up").exists()
    assert take().is_success and [x["name"] for x in items(boat, boat.pid)[""]] == ["box_x1.gcode"]
    r = take(plate=boat.old["id"])
    now = items(boat, boat.pid)["Batch 1"]
    assert r.json()["id"] == boat.old["id"] and len(now) == 2 and now[0]["name"] == "Plate 13.gcode" and now[0]["replaced"] and text(boat, now[0]["id"]).startswith(b"G1 X1\nG1")
    assert boat.app.post("/api/files/job2/project", json={"project": boat.pid}).status_code == 409           # still slicing
    assert boat.app.post("/api/files/job1/project", json={"project": "nobody"}).status_code >= 400 and take(plate="nope").status_code >= 400
