"""
fake_moonraker.py: a pretend printer for testing without touching a real one.

It answers the few Moonraker calls FDM Monster and MonsterMate use, with the
same field names Rinkhals sends on an Anycubic Kobra S1 (read from Rinkhals'
mmu_ace.py and kobra.py, release 20261203_01). Tests change its state through
the /fake/... addresses, which a real printer does not have.

Run:  python tests/fake_moonraker.py 7125 [--no-ace]
"""
import asyncio
import copy
import json
import sys
import time

import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

HAS_ACE = "--no-ace" not in sys.argv      # --no-ace: a plain Klipper printer (InfiMech etc.)
app = FastAPI()

MMU = {
    "enabled": True, "num_gates": 4, "gate": 1, "tool": 1, "print_state": "ready", "action": "Idle",
    "gate_status": [1, 1, 0, 1],
    "gate_material": ["PETG", "ASA", "", "PLA"],
    "gate_color": ["FFFFFFFF", "010101FF", "000000FF", "1017B3FF"],
    "gate_filament_name": ["PETG", "ASA", "", "PLA"],
    "gate_vendor": ["", "", "", ""],
    "gate_spool_id": [12, 7, 0, 0],
}
UNIT = {"name": "ACE 1", "num_gates": 4, "first_gate": 0, "dryer_status": "stop", "dryer_temp": 31,
        "dryer_target_temp": 0, "dryer_remaining": 0, "dryer_humidity": 18}
STATE = {
    "webhooks": {"state": "ready", "state_message": "Printer is ready"},
    "print_stats": {"state": "standby", "filename": "", "print_duration": 0.0, "total_duration": 0.0,
                    "filament_used": 0.0, "message": "", "info": {"current_layer": 0, "total_layer": 0}},
    "virtual_sdcard": {"progress": 0.0, "is_active": False, "file_position": 0},
    "display_status": {"progress": 0.0, "message": ""},
    "idle_timeout": {"state": "Idle", "printing_time": 0.0},
    "pause_resume": {"is_paused": False},
    "extruder": {"temperature": 24.0, "target": 0.0, "power": 0.0},
    "heater_bed": {"temperature": 23.0, "target": 0.0, "power": 0.0},
    "gcode_move": {"gcode_position": [0, 0, 0, 0], "speed_factor": 1.0, "extrude_factor": 1.0},
    "toolhead": {"position": [0, 0, 0, 0], "homed_axes": "xyz"},
    "motion_report": {"live_position": [0, 0, 0, 0]},
    "fan": {"speed": 0.0},
    "heaters": {"available_heaters": ["extruder", "heater_bed"]},
    "stepper_enable": {}, "system_stats": {"sysload": 0.4},
}
if HAS_ACE:
    STATE["mmu"] = MMU
    STATE["mmu_machine"] = {"num_units": 1, "unit_0": UNIT}
FILES: dict = {}            # name -> size
CALLS: list = []            # every request, so a test can count how often we poll
STARTED: list = []          # files a print was started with
DOWN = {"on": False}        # True = the printer is switched off
SOCKETS: set = set()


@app.middleware("http")
async def log_calls(request: Request, call_next):
    if not request.url.path.startswith("/fake"):
        CALLS.append((time.time(), request.method, str(request.url.path), str(request.url.query)))
        if DOWN["on"]:
            return JSONResponse({"error": {"message": "off"}}, status_code=502)
    return await call_next(request)


@app.get("/api/version")
def api_version():                     # FDM Monster checks the connection with this
    return {"server": "1.5.0", "api": "0.1", "text": "OctoPrint (Moonraker v0.9.3)"}


@app.get("/server/info")
def server_info():
    return {"result": {"klippy_connected": True, "klippy_state": "ready", "moonraker_version": "v0.9.3"}}


def _pick(query) -> dict:
    """Objects asked for in the address: ?mmu&print_stats=state,filename"""
    out = {}
    for name, fields in query.items():
        if name in STATE:
            obj = copy.deepcopy(STATE[name])
            keys = [f for f in fields.split(",") if f]
            out[name] = {k: obj.get(k) for k in keys} if keys else obj
    return out


@app.get("/printer/objects/query")
def query(request: Request):
    return {"result": {"eventtime": time.time(), "status": _pick(request.query_params)}}


@app.post("/printer/objects/subscribe")
def subscribe(request: Request):
    q = {k: v for k, v in request.query_params.items() if k != "connection_id"}
    return {"result": {"eventtime": time.time(), "status": _pick(q)}}


@app.get("/printer/objects/list")
def objects():
    return {"result": {"objects": list(STATE)}}


@app.get("/server/files/directory")
def directory():
    files = [{"filename": n, "size": s, "modified": time.time()} for n, s in FILES.items()]
    return {"result": {"dirs": [], "files": files}}


@app.get("/server/files/list")
def file_list():
    return {"result": [{"path": n, "size": s, "modified": time.time()} for n, s in FILES.items()]}


def _start(name: str):
    if STATE["print_stats"]["state"] in ("printing", "paused"):
        return JSONResponse({"error": {"code": 400, "message": "Printer is busy"}}, status_code=400)
    STARTED.append(name)
    STATE["print_stats"].update(state="printing", filename=name, print_duration=0.0,
                                info={"current_layer": 0, "total_layer": 200})
    return {"result": "ok"}


@app.post("/server/files/upload")
async def upload(file: UploadFile = File(...), print: str = Form("false")):    # noqa: A002
    data = await file.read()
    FILES[file.filename] = len(data)
    started = print == "true"
    if started:
        r = _start(file.filename)
        if isinstance(r, JSONResponse):
            return r
    return JSONResponse({"item": {"path": file.filename, "root": "gcodes"}, "print_started": started}, 201)


@app.post("/printer/print/start")
def start(filename: str):
    return _start(filename)


@app.websocket("/websocket")
async def ws(sock: WebSocket):
    await sock.accept()
    SOCKETS.add(sock)
    try:
        while True:
            msg = json.loads(await sock.receive_text())
            await sock.send_text(json.dumps({"jsonrpc": "2.0", "id": msg.get("id"),
                                             "result": {"connection_id": 1234}}))
    except WebSocketDisconnect:
        pass
    finally:
        SOCKETS.discard(sock)


# --- test controls -----------------------------------------------------------

@app.post("/fake/set")
async def fake_set(request: Request):
    """{"print_stats": {"state": "printing"}, ...} merged into the state and pushed to websockets."""
    body = await request.json()
    for name, change in body.items():
        for k, v in change.items():
            if isinstance(v, dict) and isinstance(STATE[name].get(k), dict):
                STATE[name][k].update(v)
            else:
                STATE[name][k] = v
    for s in list(SOCKETS):
        await s.send_text(json.dumps({"jsonrpc": "2.0", "method": "notify_status_update",
                                      "params": [{n: STATE[n] for n in body}, time.time()]}))
    return STATE


@app.post("/fake/push")
async def fake_push(request: Request):
    """Send exactly this to the websockets, as a real printer does: only the fields that changed."""
    body = await request.json()
    for s in list(SOCKETS):
        await s.send_text(json.dumps({"jsonrpc": "2.0", "method": "notify_status_update",
                                      "params": [body, time.time()]}))
    return len(SOCKETS)


@app.post("/fake/ace_drop")
def fake_drop():
    """What Rinkhals reports when the ACE cable drops: enabled false, one unit of four empty gates."""
    MMU.update(enabled=False, gate_status=[0] * 4, gate_material=["Unknown"] * 4,
               gate_color=["000000FF"] * 4, gate_spool_id=[0] * 4, gate_filament_name=["Unknown"] * 4)
    return MMU


@app.post("/fake/ace_back")
def fake_back():
    MMU.update(enabled=True, gate_status=[1, 1, 0, 1], gate_material=["PETG", "ASA", "", "PLA"],
               gate_color=["FFFFFFFF", "010101FF", "000000FF", "1017B3FF"], gate_spool_id=[12, 7, 0, 0])
    return MMU


@app.post("/fake/power/{on}")
def fake_power(on: int):
    DOWN["on"] = not on
    return DOWN


@app.get("/fake/calls")
def fake_calls():
    return {"calls": CALLS, "started": STARTED, "files": FILES, "sockets": len(SOCKETS)}


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 7125
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
