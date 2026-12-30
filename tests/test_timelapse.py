"""The time lapse, end to end: pretend printer and camera, real app, real ffmpeg."""
import json
import subprocess
import threading
import time

import httpx
from conftest import APP, CAM, wait_for


def frames(rig, lapse):
    return sorted(p.name for p in (rig.data / "timelapses" / lapse["printer"] / lapse["id"] / "frames").iterdir())


def finished(rig, n=1):
    return wait_for(lambda: (x := rig.lapses()) and len(x) == n and x[0]["video_state"] == "ready" and x, 40, "the video")


def seconds_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_name",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_one_still_per_layer_then_a_video(rig):
    rig.printing(0)                                    # heating: no stills yet
    wait_for(lambda: rig.printer()["recording"], what="the recording")
    time.sleep(1)
    assert rig.printer()["recording"]["frames"] == 0
    rig.layers(1, 8)
    time.sleep(1)                                      # same layer: no extra stills
    assert rig.printer()["recording"]["frames"] == 8
    rig.ends("complete")
    lapse = finished(rig)[0]
    assert lapse["status"] == "complete" and lapse["frames"] == 9 and lapse["missed"] == 0
    assert frames(rig, lapse)[0] == "f000001_L0001.jpg" and len(frames(rig, lapse)) == 9     # stills are kept
    video = rig.data / "timelapses" / lapse["printer"] / lapse["id"] / lapse["video"]
    info = seconds_of(video)
    assert info["streams"][0]["codec_name"] == "h264" and info["streams"][0]["height"] == 360
    assert info["streams"][0]["width"] == 480 and float(info["format"]["duration"]) > 3
    r = rig.app.get(f"/api/lapses/{lapse['printer']}/{lapse['id']}/video", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100      # phones need this to play a video
    # Make it again from the stills
    video.unlink()
    assert rig.app.post(f"/api/lapses/{lapse['printer']}/{lapse['id']}/remake").is_success
    wait_for(video.exists, 30, "the second video")


def test_cancelled_print_keeps_its_stills_and_gets_a_video(rig):
    rig.layers(1, 6)
    rig.ends("cancelled")
    lapse = finished(rig)[0]
    assert lapse["status"] == "cancelled" and lapse["frames"] == 6 and lapse["video"].endswith("_cancelled.mp4")


def test_failed_print_and_cancel_while_heating(rig):
    rig.printing(0)
    wait_for(lambda: rig.printer()["recording"], what="the recording")
    rig.ends("cancelled")
    wait_for(lambda: not rig.printer()["recording"], what="the end")
    assert rig.lapses() == []                          # nothing to keep, no empty folder
    rig.layers(1, 5, file="other.gcode")
    rig.ends("error")
    assert finished(rig)[0]["status"] == "failed"


def test_pi_restart_mid_print_goes_on_in_the_same_folder(rig):
    rig.layers(1, 4)
    rig.stop("app", hard=True)                         # power cut
    rig.printing(5)
    rig.start_app()
    wait_for(lambda: rig.printer()["recording"]["frames"] == 5, what="layer 5")
    rig.layers(6, 7)
    rig.ends("complete")
    assert finished(rig)[0]["frames"] == 8 and len(rig.lapses()) == 1


def test_print_ended_while_the_pi_was_off(rig):
    rig.layers(1, 5)
    rig.stop("app", hard=True)
    rig.ends("standby")
    rig.start_app()
    assert finished(rig)[0]["status"] == "stopped"


def test_same_file_printed_twice_makes_two(rig):
    rig.layers(3, 8)
    rig.stop("app")
    rig.printing(1, seconds=10)                        # while the app was off: ended and started again
    rig.start_app()
    wait_for(lambda: len(rig.lapses()) == 2, what="a second time lapse")


def test_camera_failure_doesnt_stop_it(rig):
    rig.layers(1, 2)
    rig.stop("camera", hard=True)
    rig.printing(3)
    wait_for(lambda: rig.printer()["recording"]["missed"] == 1, 30, "a missed still")
    assert "camera" in rig.printer()["recording"]["problem"]
    rig.spawn("camera", "tests/fake_camera.py", str(CAM), "5")
    time.sleep(2)
    rig.layers(4, 7)
    assert rig.printer()["recording"]["problem"] == ""
    rig.ends("complete")
    lapse = finished(rig)[0]
    assert lapse["frames"] == 7 and lapse["missed"] == 1


def test_still_address_broken_uses_the_stream(rig):
    httpx.get(f"http://127.0.0.1:{CAM + 2}", trust_env=False)
    rig.layers(1, 2)
    assert rig.printer()["recording"]["missed"] == 0


def test_printer_drops_off_wifi_mid_print(rig):
    rig.layers(1, 3)
    rig.prn.post("/fake/power/0")
    wait_for(lambda: not rig.printer()["online"], what="offline")
    assert rig.printer()["recording"]
    rig.prn.post("/fake/power/1")
    rig.layers(4, 5)
    assert len(rig.lapses()) == 1


def test_paused_takes_no_stills_and_slow_layer_does(rig):
    rig.layers(1, 2)
    rig.set(print_stats={"state": "paused"})
    time.sleep(5)
    assert rig.printer()["recording"]["frames"] == 2
    rig.printing(2)
    wait_for(lambda: rig.printer()["recording"]["frames"] >= 3, 8, "a still during a slow layer")


def test_printer_without_layer_numbers_uses_a_timer(rig):
    rig.set(print_stats={"state": "printing", "filename": "x.gcode", "print_duration": 1,
                         "info": {"current_layer": None, "total_layer": None}})
    time.sleep(1)
    assert rig.printer()["recording"]["frames"] == 0   # still in the heating wait
    wait_for(lambda: rig.printer()["recording"]["frames"] >= 3, 10, "stills by timer")


def test_many_viewers_share_one_camera_connection(rig):
    got = {}

    def view(n):
        with httpx.stream("GET", f"http://127.0.0.1:{APP}/cam/kobra-s1/stream", trust_env=False, timeout=15) as r:
            data = b""
            for chunk in r.iter_raw():
                data += chunk
                if data.count(b"\xff\xd9\r\n--monstermate") >= 3:
                    break
            got[n] = data.count(b"Content-Type: image/jpeg")
    threads = [threading.Thread(target=view, args=(n,)) for n in range(5)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert len(got) == 5 and all(v >= 3 for v in got.values())
    assert rig.app.get("/cam/kobra-s1/still.jpg").content[:2] == b"\xff\xd8"


def test_camera_off_says_so(rig):
    rig.stop("camera", hard=True)
    assert rig.app.get("/cam/kobra-s1/stream", timeout=20).status_code == 503


def test_gentle_on_the_printer(rig):
    """One small question at a time, never a websocket, never the printer's webcam."""
    rig.layers(1, 3)
    for _ in range(30):
        rig.printer()                                  # an open page must not cause extra questions
    before = len(rig.prn.get("/fake/calls").json()["calls"])
    for _ in range(50):
        rig.printer()
    after = rig.prn.get("/fake/calls").json()
    assert len(after["calls"]) - before <= 5 and after["sockets"] == 0
    assert {c[2] for c in after["calls"]} <= {"/printer/objects/query", "/server/info"}


def test_other_sites_cant_change_things_and_paths_are_safe(rig):
    assert httpx.post(f"http://127.0.0.1:{APP}/api/settings", json={}, trust_env=False).status_code == 403
    assert rig.app.get("/api/lapses/kobra-s1/..%2F..%2Fconfig.json/video").status_code == 404
    assert rig.app.post("/api/settings", json={"printers": [{"name": "A", "url": "file:///etc/passwd"}]}).status_code == 400
