"""ACE slots, spools and the send screen, against a pretend Kobra S1, Klipper printer, Pi Slicer and Spoolman."""
import http.server
import json
import threading
import time

import httpx
import pytest
from conftest import APP, wait_for

URL = "/api/send/kobra-s1/job1"
GO = {"start": True, "bed_clear": True, "level": True, "flow": False, "slot": 1, "dry": None}


def sent(rig):
    return rig.add.get("/fake/sent").json()


def ace(rig):
    return rig.printer()["ace"]


def refused(r, words):
    assert r.status_code == 409 and words in r.json()["detail"], r.text


def test_slots_show_their_spools_and_grams(send_rig):
    a = ace(send_rig)
    assert a["connected"] and [g["status"] for g in a["gates"]] == [1, 1, 0, 1]
    assert a["gates"][1]["spool"]["left_g"] == 87 and a["gates"][1]["spool"]["vendor"] == "Acme" and a["gates"][1]["loaded"]
    assert a["gates"][3]["spool"] is None and a["gates"][3]["material"] == "PLA" and a["gates"][3]["color"] == "1017B3"
    assert send_rig.app.get("/api/state").json()["printers"][1]["ace"] is None          # no ACE, nothing shown


def test_ace_dropping_out_mid_print_is_reported(send_rig):
    send_rig.printing(12)
    wait_for(lambda: send_rig.printer()["layer"] == 12)
    send_rig.prn.post("/fake/ace_drop")
    drop = wait_for(lambda: ace(send_rig)["drop"], what="the warning")
    assert drop["printing"] and drop["layer"] == 12 and drop["back"] is None
    assert ace(send_rig)["gates"][0]["material"] == "PETG"                              # what was in there is still shown
    send_rig.prn.post("/fake/ace_back")
    wait_for(lambda: ace(send_rig)["drop"]["back"], what="the ACE coming back")
    send_rig.ends("complete")
    wait_for(lambda: send_rig.printer()["state"] == "complete")
    send_rig.printing(1)
    wait_for(lambda: ace(send_rig)["drop"] is None, what="a new print to clear it")


def test_the_send_screen_offers_the_right_slot_and_safe_drying(send_rig):
    files = send_rig.app.get("/api/files").json()
    assert [f["id"] for f in files] == ["job1"]                                         # not the unfinished one or a test cube
    assert send_rig.app.get("/api/files/job1/preview.png").content.startswith(b"\x89PNG")
    o = send_rig.app.get(URL).json()
    assert o["kobra"] and not o["refused"] and o["slot"] == 1 and o["material"] == "ASA"
    assert [s["index"] for s in o["slots"]] == [0, 1, 3] and o["slots"][1]["spool"]["left_g"] == 87
    assert o["dry"]["max"] == 45 and "slot 4" in o["dry"]["why"]                        # PLA+ sits next to the ASA
    assert o["print_minutes"] == 330
    send_rig.add.post("/fake/set", json={"slots": {"3": {"empty": True}}})
    assert send_rig.app.get(URL).json()["dry"]["max"] == 65


def test_send_with_leveling_flow_and_drying(send_rig):
    r = send_rig.app.post(URL, json={**GO, "flow": True, "dry": {"temp": 44, "minutes": 330, "as_print": True}})
    assert r.status_code == 200, r.text
    assert "slot 2" in r.json()["message"] and "leveling the bed and flow calibration" in r.json()["message"] and "44°C for 5.5 hours" in r.json()["message"]
    assert sent(send_rig) == {"sent": [{"start": True, "level": True, "flow": True, "dry": False, "slot": {"index": 1, "type": "ASA", "color": "010101"}}],
                              "dried": [{"box": 0, "temp": 44, "minutes": 330, "model_id": 40002}]}
    refused(send_rig.app.post(URL, json=GO), "busy")
    assert len(sent(send_rig)["sent"]) == 1
    saved = send_rig.app.get(URL).json()["saved"]                                       # remembered for next time
    assert saved == {"level": True, "flow": True, "dry": True, "minutes": "print", "temps": {"45": 44}}
    assert "saved" in send_rig.app.get("/api/send/big-one/job1").json() and send_rig.app.get("/api/send/big-one/job1").json()["saved"] == {}


def test_never_on_a_busy_or_troubled_printer(send_rig):
    for state, words in (("printing", "busy"), ("paused", "busy"), ("error", "problem")):
        send_rig.set(print_stats={"state": state})
        refused(send_rig.app.post(URL, json=GO), words)                                 # at once: it asks the printer, not its memory
        refused(send_rig.app.post(URL, json={**GO, "start": False}), words)
        assert words in send_rig.app.get(URL).json()["refused"]
    send_rig.prn.post("/fake/power/0")
    refused(send_rig.app.post(URL, json=GO), "off or not answering")
    assert sent(send_rig)["sent"] == []


def test_needs_a_clear_bed_a_filled_slot_and_a_safe_temperature(send_rig):
    refused(send_rig.app.post(URL, json={**GO, "bed_clear": False}), "bed is clear")
    for slot in (None, 2, 9, "x"):
        refused(send_rig.app.post(URL, json={**GO, "slot": slot}), "Pick an ACE slot")
    for dry, words in (({"temp": 60, "minutes": 240}, "slot 4 holds PLA+"), ({"temp": 20, "minutes": 240}, "35 to 45"),
                       ({"temp": 45, "minutes": 5}, "half an hour"), ({"temp": None}, "temperature and time")):
        refused(send_rig.app.post(URL, json={**GO, "dry": dry}), words)
    send_rig.prn.post("/fake/ace_drop")
    wait_for(lambda: not ace(send_rig)["connected"])
    refused(send_rig.app.post(URL, json=GO), "ACE isn't connected")
    assert sent(send_rig) == {"sent": [], "dried": []}
    assert httpx.post(f"http://127.0.0.1:{APP}{URL}", json=GO, trust_env=False).status_code == 403       # another web site can't press it


def test_a_double_press_sends_once(send_rig):
    send_rig.add.post("/fake/set", json={"slow": 1})
    got = []
    threads = [threading.Thread(target=lambda: got.append(send_rig.app.post(URL, json=GO).status_code)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(got) == [200, 409, 409, 409] and len(sent(send_rig)["sent"]) == 1
    send_rig.ends("standby")                          # the printer hasn't shown the print yet
    refused(send_rig.app.post(URL, json=GO), "just sent")


def test_problems_are_passed_on(send_rig):
    send_rig.add.post("/fake/set", json={"refuse": "The printer refused it (code 1)."})
    refused(send_rig.app.post(URL, json=GO), "code 1")
    send_rig.add.post("/fake/set", json={"refuse": "", "dry_refuse": "code 11505"})
    r = send_rig.app.post(URL, json={**GO, "dry": {"temp": 45, "minutes": 60}}).json()  # a clear no may be tried again at once
    assert "Sent" in r["message"] and "11505" in r["dry_error"]
    send_rig.stop("addons", hard=True)
    refused(send_rig.app.get("/api/files"), "isn't answering")
    assert send_rig.app.get("/api/state").status_code == 200


def test_another_printer_gets_a_plain_upload_and_only_its_own_files(send_rig):
    url = "/api/send/big-one/job1"
    refused(send_rig.app.post(url, json=GO), "Takes files sliced for")
    s = send_rig.app.get("/api/settings").json()
    assert s["pislicer_password"] == "(saved)"
    s["printers"][1]["accepts"] = "InfiMech"
    send_rig.app.post("/api/settings", json=s)
    refused(send_rig.app.post(url, json=GO), "sliced for Anycubic Kobra S1")
    s["printers"][1]["accepts"] = "kobra"             # pretend it is one more Kobra
    send_rig.app.post("/api/settings", json=s)
    o = send_rig.app.get(url).json()
    assert not o["refused"] and not o["kobra"] and "slots" not in o                     # no ACE options here
    assert send_rig.app.post(url, json={**GO, "start": False}).json()["message"] == "The file is on the printer"
    assert send_rig.klipper.get("/fake/calls").json()["started"] == []
    assert "starting" in send_rig.app.post(url, json=GO).json()["message"]
    k = send_rig.klipper.get("/fake/calls").json()
    assert k["started"] == ["box_x1.gcode"] and k["files"] == {"box_x1.gcode": 600000}
    assert not list((send_rig.data / "tmp").iterdir()) and sent(send_rig)["sent"] == []


def test_kobra_extras_stay_off_when_pi_slicer_has_them_off(send_rig):
    send_rig.add.post("/fake/set", json={"kobra_s1": False})
    assert not send_rig.app.get(URL).json()["kobra"]
    assert send_rig.app.post(URL, json=GO).status_code == 200
    assert sent(send_rig)["sent"] == [{"start": True}]


def test_ace_is_asked_gently(send_rig):
    calls = send_rig.prn.get("/fake/calls").json()["calls"]
    time.sleep(1)
    new = send_rig.prn.get("/fake/calls").json()["calls"][len(calls):]
    assert {c[2] for c in new} == {"/printer/objects/query"} and send_rig.prn.get("/fake/calls").json()["sockets"] == 0


# --- telling the house before a print starts --------------------------------------------

class House:
    """A pretend Home Assistant webhook. Notes when it was called and what the printer had been sent by then."""

    def __init__(self, look):
        house, self.calls, self.on_call = self, [], None

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                house.calls.append((time.time(), self.path, look()))
                if house.on_call:
                    house.on_call()
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/webhook/print-coming"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def tell(rig, url):
    s = rig.app.get("/api/settings").json()
    r = rig.app.post("/api/settings", json={**s, "before_start_url": url})
    assert r.status_code == 200, r.text
    wait_for(lambda: rig.printer()["ace"], what="the ACE after saving")


@pytest.fixture
def house(send_rig):
    h = House(lambda: len(sent(send_rig)["sent"]))
    tell(send_rig, h.url)
    yield h
    h.close()


def test_the_house_is_told_and_gets_its_time_before_the_start(send_rig, house):
    assert send_rig.app.get(URL).json()["wait"] == 1                                    # shown on the send screen
    r = send_rig.app.post(URL, json=GO)
    assert r.status_code == 200 and "didn't answer" not in r.json()["message"], r.text
    assert [c[1:] for c in house.calls] == [("/api/webhook/print-coming", 0)] * 2       # both calls before anything was sent
    assert house.calls[1][0] - house.calls[0][0] >= 1 and len(sent(send_rig)["sent"]) == 1


def test_sending_without_starting_tells_nobody(send_rig, house):
    assert send_rig.app.post(URL, json={**GO, "start": False}).status_code == 200
    refused(send_rig.app.post(URL, json={**GO, "bed_clear": False}), "bed is clear")
    refused(send_rig.app.post(URL, json={**GO, "slot": 2}), "Pick an ACE slot")
    assert house.calls == []


def test_a_plain_printer_waits_too(send_rig, house):
    s = send_rig.app.get("/api/settings").json()
    s["printers"][1]["accepts"] = "Kobra"
    send_rig.app.post("/api/settings", json=s)
    wait_for(lambda: send_rig.app.get("/api/state").json()["printers"][1]["online"])
    r = send_rig.app.post("/api/send/big-one/job1", json={"start": True, "bed_clear": True})
    assert r.status_code == 200 and len(house.calls) == 2, r.text


def test_a_silent_house_never_stops_a_print(send_rig, house):
    house.close()
    began = time.time()
    r = send_rig.app.post(URL, json=GO)
    assert r.status_code == 200 and "started without waiting" in r.json()["message"], r.text
    assert time.time() - began < 6 and len(sent(send_rig)["sent"]) == 1


def test_a_printer_that_got_busy_during_the_wait_is_left_alone(send_rig, house):
    house.on_call = lambda: send_rig.set(print_stats={"state": "printing"})
    refused(send_rig.app.post(URL, json=GO), "busy")
    assert len(house.calls) == 1 and sent(send_rig)["sent"] == []
    house.on_call = None
    send_rig.ends("standby")                                                            # nothing was started, so no two-minute pause
    assert send_rig.app.post(URL, json=GO).status_code == 200


def test_the_address_can_come_from_env_and_be_cleared(send_rig, house):
    path = send_rig.data / "config.json"
    send_rig.stop("app")
    cfg = json.loads(path.read_text())
    del cfg["before_start_url"]                                                         # as 0.3.0 left it
    path.write_text(json.dumps(cfg))
    send_rig.start_app(BEFORE_START_URL=house.url)
    assert send_rig.app.get("/api/settings").json()["before_start_url"] == house.url
    tell(send_rig, "")
    send_rig.stop("app")
    send_rig.start_app(BEFORE_START_URL=house.url)                                      # cleared on the page stays cleared
    assert send_rig.app.get("/api/settings").json()["before_start_url"] == ""


def test_the_shelf_holds_every_spool_that_is_in_no_printer(send_rig):
    shelf = send_rig.app.get("/api/state").json()["shelf"]
    assert {s["id"]: s["filled"] for s in shelf["spools"]} == {1: 10, 3: 20, 4: 30, 5: 50, 6: None} and not shelf["error"]
    assert [s["place"] for s in shelf["spools"] if s["id"] in (1, 3)] == ["Storage Tub", ""]       # Spoolman's location
    assert next(s for s in shelf["spools"] if s["id"] == 4)["colors"] == ["FF0000", "00FF00", "0000FF"]
    assert [g["spool"] and g["spool"]["filled"] for g in ace(send_rig)["gates"]] == [60, 10, None, None]
    send_rig.set(mmu={"gate_status": [0, 1, 0, 1]})            # taken out, though the slot still carries its number
    wait_for(lambda: 12 in [s["id"] for s in send_rig.app.get("/api/state").json()["shelf"]["spools"]], what="the spool on the shelf")


def test_the_dryer_of_a_printer_that_is_off(send_rig):
    send_rig.prn.post("/fake/power/0")
    wait_for(lambda: not send_rig.printer()["online"], what="the printer to go away")
    refused(send_rig.app.get("/api/dryer/kobra-s1"), "off or not answering")


def test_the_air_in_the_storage_box(send_rig):
    def said(**body):
        return send_rig.app.post("/api/storage", json=body).json()["ok"], send_rig.app.get("/api/state").json()["storage"]
    assert send_rig.app.get("/api/state").json()["storage"] is None
    assert httpx.post(f"http://127.0.0.1:{APP}/api/storage", json={"humidity": 1}, trust_env=False).status_code == 403
    ok, s = said(temperature="55.76", unit="°F", humidity="42", battery="100", age=30)          # Home Assistant's states are text
    assert ok and (s["temperature"], s["unit"], s["humidity"], s["battery"], s["old"]) == (55.76, "F", 42, 100, False) and 25 < time.time() - s["at"] < 40
    ok, s = said(temperature="unavailable", humidity="unknown", age=5)
    assert not ok and s["humidity"] == 42                                                       # the last good one stays
    for bad in ("nan", "inf", 4000, None, [1]):
        assert not said(temperature=bad)[0]
    ok, s = said(temperature=13, humidity=41, age=4 * 3600)                                     # the sensor went quiet, Home Assistant repeats it
    assert ok and s["old"] and s["unit"] == "C" and s["battery"] is None
    assert send_rig.app.post("/api/storage", json=[1]).json() == {"ok": False}
    send_rig.stop("app")                                                                         # an update: the reading is still there, and as old as it was
    send_rig.start_app()
    assert send_rig.app.get("/api/state").json()["storage"] == s
    send_rig.stop("app")
    (send_rig.data / "storage.json").write_text('{"unit":')                                     # a broken file is no reading, and no trouble
    send_rig.start_app()
    assert send_rig.app.get("/api/state").json()["storage"] is None
