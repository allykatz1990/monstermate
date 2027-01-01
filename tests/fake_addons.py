"""
fake_addons.py: a pretend Pi Slicer and a pretend Spoolman in one, for the tests.
Same addresses and field names as Pi Slicer 0.3.1 (app/main.py, app/ace.py) and
Spoolman's API. It has a password, like a Pi Slicer that is locked.

Run:  python tests/fake_addons.py 8090 http://127.0.0.1:7125
"""
import json
import sys
import time

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

PRINTER = sys.argv[2]
app = FastAPI()
S = {"kobra_s1": True, "ace_ok": True, "slow": 0, "refuse": "", "old": False, "dry_refuse": ""}
SENT, DRIED, TAKEN = [], [], []
SLOTS = [{"index": 0, "type": "PETG", "color": "FFFFFF", "empty": False, "loaded": False},
         {"index": 1, "type": "ASA", "color": "010101", "empty": False, "loaded": True},
         {"index": 2, "type": "", "color": "808080", "empty": True, "loaded": False},
         {"index": 3, "type": "PLA+", "color": "1017B3", "empty": False, "loaded": False}]
JOBS = [{"id": "job1", "status": "done", "gcode": "box_x1.gcode", "model_name": "box.stl", "created": "2026-12-29T18:00:00",
         "machine": "Anycubic Kobra S1 0.4 nozzle", "filament": "My ASA", "preview": True,
         "stats": {"time": "5h 10m", "seconds": 18600, "grams": 120.0}, "spool": {"id": 7}},
        {"id": "job2", "status": "slicing", "model_name": "wait.stl"},
        {"id": "job3", "status": "done", "gcode": "test.gcode", "test_for": {"kind": "process"}}]


@app.middleware("http")
async def lock(request: Request, call_next):
    p = request.url.path
    if p.startswith("/api/") and not p.startswith(("/api/v1", "/api/health")) and request.cookies.get("ps_auth") != "yes":
        return JSONResponse({"detail": "Log in first"}, 401)
    return await call_next(request)


@app.post("/login")
def login(password: str = Form(...)):
    r = RedirectResponse("/", 303)
    if password == "secret":
        r.set_cookie("ps_auth", "yes")
    return r


@app.get("/api/settings")
def settings():
    return {"settings": {"moonraker_url": PRINTER}}


@app.get("/api/features")
def features():
    return {"kobra_s1": S["kobra_s1"]}


@app.post("/api/plate")
def take_plate(files: list[UploadFile] = File(...), plan: str = Form(...)):
    if S["old"]:                                     # Pi Slicer 0.3.1 has no such page
        return JSONResponse({"detail": "Not Found"}, 404)
    if S["refuse"]:
        return JSONResponse({"detail": S["refuse"]}, 400)
    TAKEN.append({"plan": json.loads(plan), "files": [[f.filename, f.file.read().decode("latin-1")] for f in files]})
    return {"upload_id": f"up{len(TAKEN)}", "name": json.loads(plan)["name"], "size": 1}


@app.post("/api/upload")
def take_one(file: UploadFile = File(...)):
    TAKEN.append({"plan": None, "files": [[file.filename, file.file.read().decode("latin-1")]]})
    return {"upload_id": f"up{len(TAKEN)}", "name": file.filename, "size": 1}


@app.get("/taken")
def taken():
    return TAKEN


@app.get("/api/profiles")
def profiles():
    return {"filament": [{"name": "My ASA", "material": "ASA"}]}


@app.get("/api/jobs")
def jobs():
    return JOBS


@app.get("/api/jobs/{job}")
def job_(job: str):
    return next((j for j in JOBS if j["id"] == job), None) or JSONResponse({"detail": "No such job"}, 404)


@app.get("/api/jobs/{job}/preview.png")
def preview(job: str):
    return Response(b"\x89PNG fake", media_type="image/png")


@app.get("/api/jobs/{job}/download")
def download(job: str):
    return Response(b"G1 X1\n" * 100000, media_type="application/octet-stream")


@app.post("/api/jobs/{job}/send")
async def send(job: str, request: Request):
    body = await request.json()
    time.sleep(S["slow"])
    if S["refuse"]:
        return JSONResponse({"detail": S["refuse"]}, 400)
    SENT.append(body)
    if body.get("start"):
        httpx.post(f"{PRINTER}/printer/print/start", params={"filename": "box_x1.gcode"}, trust_env=False)
    return {"ok": True}


@app.get("/api/ace")
def ace():
    if not S["ace_ok"]:
        return {"ok": False, "error": "LAN Mode is off on the printer", "boxes": [], "presets": {}}
    return {"ok": True, "boxes": [{"id": 0, "model_id": 40002, "temp": 31, "max_temp": 65, "drying": False, "slots": SLOTS}],
            "presets": {"PLA": [45, 240], "PETG": [65, 240], "ASA": [65, 240], "PA": [65, 480]}}


@app.post("/api/ace/dry")
async def dry(request: Request):
    body = await request.json()
    if S["dry_refuse"]:
        return JSONResponse({"detail": S["dry_refuse"]}, 400)
    DRIED.append(body)
    return {"box": body["box"], "temp": body["temp"], "minutes": body["minutes"]}


@app.get("/api/v1/spool")
def spools():
    return [{"id": 7, "remaining_weight": 87.4, "filament": {"name": "Black", "material": "ASA", "color_hex": "010101", "vendor": {"name": "Acme"}}},
            {"id": 12, "remaining_weight": 640, "filament": {"name": "White", "material": "PETG"}},
            # in storage: each with its own idea of how much a full spool holds
            {"id": 1, "remaining_weight": 140.7, "initial_weight": 1000, "location": " Storage Tub ", "filament": {"name": "Black", "material": "ASA", "color_hex": "000000", "vendor": {"name": "Acme"}}},
            {"id": 3, "remaining_weight": 160, "filament": {"name": "Blue", "material": "ASA", "weight": 1000, "color_hex": "0000FF", "vendor": {"name": "Acme"}}},
            {"id": 4, "remaining_weight": 318, "filament": {"name": "Rainbow", "material": "PLA", "multi_color_hexes": "FF0000,00FF00,0000FF"}},
            {"id": 5, "remaining_weight": 250, "initial_weight": 500, "filament": {"name": "Clear", "material": "TPU", "color_hex": "F5F5DC"}},
            {"id": 6, "remaining_weight": None, "filament": {"name": "Mystery", "material": "PLA"}}]


@app.post("/fake/set")
async def fake_set(request: Request):
    body = await request.json()
    for i, change in (body.pop("slots", None) or {}).items():
        SLOTS[int(i)].update(change)
    S.update(body)
    return S


@app.get("/fake/sent")
def fake_sent():
    return {"sent": SENT, "dried": DRIED}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
