"""STL files sorted by batch, a zip as its own batch, and slicing exactly one of them."""
import datetime
import json

import pytest
from conftest import wait_for
from test_batch import box
from test_projects import add_zip, look, new, plate, zipped
from test_share import sliced


def put(rig, pid, path, data):
    return rig.app.put(f"/api/projects/{pid}/file", params={"path": path}, content=data).raise_for_status()


def zip_in(rig, pid, name, files):
    r = rig.app.put(f"/api/projects/{pid}/zip", params={"name": name}, content=zipped(files)).raise_for_status()
    wait_for(lambda: (look(rig, pid)["work"] or {}).get("finished"), what="the zip")
    return r


def batches(rig, pid):
    p = look(rig, pid)
    return {b: sorted(m["title"] for m in p["models"] if b in m["batches"]) for b in p["batches"]}


STATION = {"rail_test.stl": box(20, 20, 5), "pi_box.stl": box(60, 40, 20), "Shore station guide.md": b"| File | Walls |\n|---|---|\n| `rail_test` | 4 |\n| `pi_box` | 6 |\n\nAll of it in ASA.\n"}


@pytest.fixture
def boat(send_rig):
    """Like a real one: plates in batches, and the STL files added later, all loose."""
    send_rig.pid = pid = new(send_rig, "Boat")
    add_zip(send_rig, pid, {"Batch 1 Hull/Plate 1.gcode": sliced("hull", "lid"), "Batch 1 Hull/Plate 2.gcode": sliced("hull"), "Batch 2 Deck/Plate 1.gcode": sliced("deck", "deck", "lid")})
    for n in ("hull", "lid", "deck", "spare"):
        put(send_rig, pid, f"{n}.stl", box(30, 30, 5))
    put(send_rig, pid, "build instructions.md", b"| Part | Walls |\n|---|---|\n| hull | 5 |\n\nThe deck is mirrored, with a brim.\n")
    return send_rig


def test_by_the_plates_they_are_on(boat):
    assert batches(boat, boat.pid) == {"Batch 1 Hull": ["hull", "lid"], "Batch 2 Deck": ["deck", "lid"], "": ["spare"]}
    boat.app.post(f"/api/projects/{boat.pid}/order", json={"stage": "Batch 2 Deck", "by": -1}).raise_for_status()
    assert look(boat, boat.pid)["batches"] == ["Batch 2 Deck", "Batch 1 Hull", ""]                       # in your own order
    put(boat, boat.pid, "tests/box.stl", box(5, 5, 5))
    assert look(boat, boat.pid)["batches"] == ["Batch 2 Deck", "Batch 1 Hull", "tests", ""]


def test_a_new_zip_is_its_own_batch(boat):
    zip_in(boat, boat.pid, "Shore station (1).zip", STATION)
    got = batches(boat, boat.pid)
    assert got["Shore station"] == ["pi_box", "rail_test"] and got["Batch 1 Hull"] == ["hull", "lid"]
    assert [(d["name"], d["folder"]) for d in look(boat, boat.pid)["docs"]] == [("build instructions.md", ""), ("Shore station guide.md", "Shore station")]
    zip_in(boat, boat.pid, "Shore station.zip", STATION)                                                 # once more: nothing doubles
    assert look(boat, boat.pid)["work"]["added"] == 0 and batches(boat, boat.pid) == got
    # a newer version of the boat's own files takes their place, whatever the zip is called
    zip_in(boat, boat.pid, "all parts.zip", {"hull.stl": box(31, 30, 5), "lid.stl": box(31, 30, 5), "deck.stl": box(31, 30, 5), "wing.stl": box(9, 9, 9)})
    assert "all parts" not in batches(boat, boat.pid) and batches(boat, boat.pid)[""] == ["spare", "wing"] and len(look(boat, boat.pid)["models"]) == 7
    # plates and folders go where they always did, and a name can't lead outside
    zip_in(boat, boat.pid, "../../x.zip", {"Batch 3/Plate 1.gcode": plate(), "Batch 3/a.stl": box(4, 4, 4), "b.stl": box(4, 4, 4)})
    p = look(boat, boat.pid)
    assert "Batch 3" in p["batches"] and not any(".." in b or "/" in b for b in p["batches"])
    fresh = new(boat, "New")
    zip_in(boat, fresh, "New.zip", STATION)                                                              # the first zip of a project is the project
    assert look(boat, fresh)["batches"] == [""]


def test_one_whole_batch(boat):
    zip_in(boat, boat.pid, "Shore station.zip", STATION)
    ask = lambda b: boat.app.get(f"/api/projects/{boat.pid}/batch", params={"folder": b}).json()           # noqa: E731
    s = ask("Shore station")
    assert {f["name"]: f["guide"]["values"]["walls"] for f in s["files"]} == {"rail_test": 4, "pi_box": 6}
    assert s["docs"] == ["Shore station guide.md"] and s["also"] == [] and not s["sliced"]                 # the boat's guide talks about other parts
    h = {f["name"]: f["guide"] for f in ask("Batch 1 Hull")["files"]}
    assert set(h) == {"hull", "lid"} and h["hull"]["values"]["count"] == 2 and h["hull"]["values"]["walls"] == 5 and h["lid"]["values"]["count"] == 1
    d = ask("Batch 2 Deck")
    assert d["sliced"] and {f["name"]: f["guide"]["values"]["count"] for f in d["files"]} == {"deck": 2, "lid": 1} and not any(f["guide"]["skip"] for f in d["files"])


def test_the_files_of_an_earlier_zip_are_sorted_once(boat):
    """Before this update they lay loose between the others. The boat's own stay exactly where they are."""
    for n, raw in STATION.items():
        put(boat, boat.pid, n, raw)
    boat.stop("app")
    f = boat.data / "projects" / boat.pid / "project.json"
    p = json.loads(f.read_text())
    early = (datetime.datetime.now().astimezone() - datetime.timedelta(hours=9)).isoformat(timespec="seconds")
    for x in [x for on in ("files", "models", "docs") for x in p[on].values() if x["name"] not in STATION]:
        x["added"] = early
    assert p.pop("sorted")                                                                               # a new project needs none of this
    f.write_text(json.dumps(p))
    before = {on: {k: dict(v) for k, v in p[on].items()} for on in ("files", "models", "docs")}
    boat.start_app()
    got = batches(boat, boat.pid)
    assert got == {"Batch 1 Hull": ["hull", "lid"], "Batch 2 Deck": ["deck", "lid"], "Shore station": ["pi_box", "rail_test"], "": ["spare"]}
    after = json.loads(f.read_text())
    for on, files in before.items():
        assert {k for k in files} == set(after[on])
        assert all(after[on][k] == ({**v, "stage": "Shore station"} if v["name"] in STATION else v) for k, v in files.items())
    for m in look(boat, boat.pid)["models"]:
        assert boat.app.get(f"/api/projects/{boat.pid}/models/{m['id']}/file").raise_for_status().content[:5] in (b"solid", box(1, 1, 1)[:5])
    assert not (f.parent / "models" / "pi_box.stl").exists() and (f.parent / "models" / "Shore station" / "pi_box.stl").is_file()


def test_an_update_in_the_middle_of_a_print_sends_nothing(boat):
    """Started again while it prints and dries: the app only listens. That the time lapse and the check mark go on is in test_timelapse and test_projects."""
    boat.spawn("lan", "tests/fake_lan.py", str(boat.prn.base_url).rstrip("/"))
    wait_for(lambda: boat.lan.get("/info").is_success, what="the pretend LAN Mode")
    id_ = boat.printer()["id"]
    boat.printing(3)
    wait_for(lambda: boat.printer()["state"] == "printing")
    boat.app.post(f"/api/dryer/{id_}", json={"on": True, "temp": 45, "minutes": 60}).raise_for_status()
    sent, calls = (lambda: [m for m in boat.lan.get("/fake/got").json()["got"] if m["action"] not in ("query", "getInfo")]), (lambda: boat.prn.get("/fake/calls").json())
    before, started = sent(), calls()["started"]
    assert [m["action"] for m in before]                       # the drying was really asked for, once
    boat.stop("app")
    boat.start_app()
    boat.printing(4)
    wait_for(lambda: boat.printer()["layer"] == 4, what="the next layer")
    wait_for(lambda: boat.printer()["ace"])
    assert sent() == before and calls()["started"] == started
    assert not [c for c in calls()["calls"] if "print" in str(c).lower() and "start" in str(c).lower() or "cancel" in str(c).lower() or "gcode/script" in str(c)]
