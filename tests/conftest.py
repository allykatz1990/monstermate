"""Starts the pretend printer, the pretend camera and the real app, with short waits."""
import os
import pathlib
import subprocess
import sys
import time

import httpx
import pytest

ROOT = pathlib.Path(__file__).parent.parent
PRN, CAM, APP = 17125, 18080, 18095
OK = {"X-MonsterMate": "1"}


def wait_for(check, seconds=15, what="something"):
    end = time.time() + seconds
    while time.time() < end:
        try:
            got = check()
            if got:
                return got
        except (httpx.HTTPError, KeyError, IndexError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"Waited {seconds} s for {what}")


class Rig:
    def __init__(self, data):
        self.data, self.procs = data, {}
        self.app = httpx.Client(base_url=f"http://127.0.0.1:{APP}", timeout=15, trust_env=False, headers=OK)
        self.prn = httpx.Client(base_url=f"http://127.0.0.1:{PRN}", timeout=5, trust_env=False)

    def spawn(self, name, *cmd, **env):
        self.procs[name] = subprocess.Popen([sys.executable, *cmd], cwd=ROOT, env={**os.environ, **env})

    def start_app(self):
        self.spawn("app", "-m", "uvicorn", "app.main:app", "--port", str(APP), "--log-level", "warning",
                   DATA_DIR=str(self.data), PRINTER_NAME="Kobra S1", PRINTER_URL=f"http://127.0.0.1:{PRN}",
                   CAMERA_STREAM_URL=f"http://127.0.0.1:{CAM}", CAMERA_SNAPSHOT_URL=f"http://127.0.0.1:{CAM + 1}",
                   POLL_PRINTING="0.2", POLL_IDLE="0.2", POLL_OFFLINE="0.3", TIMELAPSE_MAX_GAP="4",
                   TIMELAPSE_NO_LAYER_WAIT="2", TIMELAPSE_NO_LAYER_INTERVAL="0.5", TIMELAPSE_MIN_FREE_GB="0.1",
                   TIMELAPSE_HEIGHT="360")
        wait_for(lambda: self.app.get("/api/health").json()["ok"], what="the app")

    def stop(self, name, hard=False):
        p = self.procs.pop(name)
        p.kill() if hard else p.terminate()
        p.wait(10)

    def set(self, **objects):
        self.prn.post("/fake/set", json=objects).raise_for_status()

    def printing(self, layer, file="box.gcode", seconds=None, total=20):
        self.set(print_stats={"state": "printing", "filename": file,
                              "print_duration": layer * 60 if seconds is None else seconds,
                              "info": {"current_layer": layer, "total_layer": total}})

    def ends(self, state):
        self.set(print_stats={"state": state, "info": {"current_layer": 0, "total_layer": 0}, "print_duration": 0})

    def printer(self):
        return self.app.get("/api/state").json()["printers"][0]

    def lapses(self):
        return self.app.get("/api/lapses").json()

    def layers(self, first, last, **kw):
        """Print these layers, waiting for each still."""
        for n in range(first, last + 1):
            have = (self.printer()["recording"] or {"frames": 0})["frames"]
            self.printing(n, **kw)
            wait_for(lambda: (self.printer()["recording"] or {"frames": 0})["frames"] > have, what=f"layer {n}'s still")


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    r.spawn("printer", "tests/fake_moonraker.py", str(PRN))
    r.spawn("camera", "tests/fake_camera.py", str(CAM), "5")
    wait_for(lambda: r.prn.get("/server/info").is_success, what="the pretend printer")
    wait_for(lambda: httpx.get(f"http://127.0.0.1:{CAM + 1}", trust_env=False, timeout=5).is_success, what="the pretend camera")
    r.start_app()
    yield r
    for name in list(r.procs):
        r.stop(name, hard=True)
