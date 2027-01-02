"""
main.py: the web server (FastAPI). Serves the page, the camera relay and a small
JSON API.

  GET  /                                   the page
  GET  /cam/{printer}/stream               live camera for any number of viewers
  GET  /cam/{printer}/still.jpg            one picture
  GET  /api/state                          every printer, as last seen (never asks the printer)
  GET  /api/dryer/{printer}                the ACE's dryer: its limits and your last choice
  POST /api/dryer/{printer}                {on, temp, minutes}: start, change or stop it
  POST /api/storage                        {temperature, unit, humidity, battery, age}: the air in the spools' box
  GET  /api/lapses                         finished and running time lapses
  GET  /api/lapses/{printer}/{id}/video    the video   (?download=1 to save it)
  GET  /api/lapses/{printer}/{id}/last.jpg its newest still
  POST /api/lapses/{printer}/{id}/remake   make the video again from the stills
  GET  /api/files                          Pi Slicer's finished files
  GET  /api/files/{job}/preview.png        a file's picture   (.../gcode: the file, for the 3D view)
  GET  /api/send/{printer}/{job}           what the send screen shows
  POST /api/send/{printer}/{job}           send it (and start it, if asked)
  GET  /api/projects                       projects, how much is left, free disk space
  POST /api/projects                       {name}: a new project
  GET  /api/projects/{project}             its stages and files
  POST /api/projects/{project}/plan        [{path, size}]: where a folder's files will go
  PUT  /api/projects/{project}/file?path=  one G-code, 3MF, STL or .md file, as the plain request body
  PUT  /api/projects/{project}/zip         a zip, unpacked in the background
  POST /api/projects/{project}/order       {stage, by}: move a stage up or down
  POST /api/projects/{project}/delete      the project and all its files
  POST /api/projects/{project}/note        {stage, text}: a note on a stage, or on the project without one
  GET  /api/projects/{project}/bases.zip, models.zip   all its 3MF or STL files
  GET  /api/projects/{project}/batch?folder=   its STL files, and what the guides say about each
  POST /api/projects/{project}/batch       {stage, machine, plates}: slice plates the page laid out (batch.py)
  POST /api/projects/{project}/batch/stop, again, hide
  GET  /api/slicer/profiles                Pi Slicer's profiles. PUT ?name= adds one
  GET  /api/slicer/temperature?machine=&filament=   the nozzle temperature of one of its filament profiles
  POST /api/projects/{project}/slice       {name, parts: [{id, as_is, mirrored}]}: hand STL files to Pi Slicer
  POST .../files/{file}/printed, .../delete   GET .../files/{file}/picture, .../gcode
  GET  .../bases/{file}/file, POST .../delete   a 3MF file; the same under models/ (STL) and docs/ (.md)
  GET  /api/send/{printer}/file/{project}/{file}, POST   the send screen for one of them
  GET  /api/printfile/{word}/{name}        where a Kobra fetches the print it was told to start
  GET  /api/settings, POST /api/settings   printers and add-ons

It is meant for a home network. There is no login, so don't put it on the internet.
"""
import contextlib
import pathlib
import re
import urllib.parse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import batch, config, dryer, projects, sender, share, storage, timelapse
from .addons import AddonError
from .camera import BOUNDARY
from .watcher import Watchers

VERSION = "0.14.0"
STATIC = pathlib.Path(__file__).parent / "static"
watchers = Watchers()
batches = batch.Batches(lambda: watchers.slicer)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    config.load()                          # makes the data folder on the very first start
    projects.start()
    await watchers.reload()
    batches.start()
    yield
    await batches.close()
    await watchers.close()


app = FastAPI(title="MonsterMate", version=VERSION, docs_url=None, redoc_url=None, lifespan=_lifespan)


@app.middleware("http")
async def only_our_page_may_change_things(request: Request, call_next):
    """
    Other web sites you visit could try to send commands to this address from
    your own browser. They can't add this header without permission, which is
    never given, so anything that changes something has to carry it.
    """
    if request.method not in ("GET", "HEAD") and request.headers.get("x-monstermate") != "1":
        return JSONResponse({"detail": "Missing X-MonsterMate header"}, status_code=403)
    return await call_next(request)


def _watch(printer_id: str):
    w = watchers.all.get(printer_id)
    if not w:
        raise HTTPException(404, "No such printer")
    return w


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


# --- camera ---------------------------------------------------------------------

@app.get("/cam/{printer_id}/stream")
async def stream(printer_id: str):
    relay = _watch(printer_id).relay
    if not relay.stream_url:
        raise HTTPException(404, "No camera is set for this printer")
    pic = await relay.first()
    if pic is None:                        # a clear error lets FDM Monster show "unavailable"
        raise HTTPException(503, relay.error or "The camera isn't answering")
    return StreamingResponse(relay.watch(pic), headers={"Cache-Control": "no-store"},
                             media_type=f"multipart/x-mixed-replace;boundary={BOUNDARY}")


@app.get("/cam/{printer_id}/still.jpg")
async def still(printer_id: str):
    try:
        pic = await _watch(printer_id).relay.still()
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return Response(pic, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# --- printers ---------------------------------------------------------------------

def _ace(w, spools: dict) -> dict | None:
    if not w.ace:
        return None
    return {**w.ace, "drop": w.ace_drop, "gates": [{**g, "spool": spools.get(g["spool_id"])} for g in w.ace["gates"]]}


def _shelf(spools: dict) -> dict | None:
    """Every spool Spoolman knows that isn't in a printer right now. None without Spoolman."""
    if not watchers.spoolman.url:
        return None
    # An empty slot can still carry the number of the spool that was in it.
    used = {g["spool_id"] for w in watchers.all.values() if w.ace for g in w.ace["gates"] if g["status"] != 0}
    return {"spools": [s for s in spools.values() if s["id"] not in used], "error": watchers.spoolman.error}


@app.get("/api/state")
async def state():
    spools = await watchers.spoolman.get()          # asks Spoolman once a minute at most
    return {"version": VERSION, "files": bool(watchers.slicer.url), "shelf": _shelf(spools), "storage": storage.now(), "printers": [
        {"id": w.cfg["id"], "name": w.cfg["name"], "camera": w.has_camera, "timelapse": w.cfg["timelapse"],
         "checked": w.checked, "recording": w.recorder.live(),
         "ace": _ace(w, spools), **w.status}
        for w in watchers.all.values()]}


@app.post("/api/storage")
async def storage_reading(request: Request):
    body = await request.json()
    return {"ok": isinstance(body, dict) and storage.take(body)}


@app.get("/api/dryer/{printer_id}")
async def dryer_options(printer_id: str):
    return await dryer.options(_watch(printer_id))


@app.post("/api/dryer/{printer_id}")
async def dryer_change(printer_id: str, request: Request):
    return await dryer.change(_watch(printer_id), await request.json())


# --- files from Pi Slicer ------------------------------------------------------------

@app.exception_handler(AddonError)
async def _addon_error(_request, e: AddonError):
    return JSONResponse({"detail": str(e)}, status_code=409)


def _job_id(job_id: str) -> str:
    """Only a plain id may become part of an address on Pi Slicer."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
        raise HTTPException(404, "No such file")
    return job_id


@app.get("/api/files")
async def files():
    return [{"id": j["id"], "name": j.get("gcode") or j.get("model_name"), "created": j.get("created"), "machine": j.get("machine"),
             "filament": j.get("filament"), "preview": bool(j.get("preview")), "time": (j.get("stats") or {}).get("time"),
             "grams": (j.get("stats") or {}).get("grams")}
            for j in await watchers.slicer.get("/api/jobs") if j.get("status") == "done" and not j.get("test_for")]


@app.get("/api/files/{job_id}/preview.png")
async def preview(job_id: str):
    return Response(await watchers.slicer.raw(f"/api/jobs/{_job_id(job_id)}/preview.png"), media_type="image/png",
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/files/{job_id}/gcode")
async def job_gcode(job_id: str):
    """Pi Slicer's file, passed on as it comes in: the 3D view runs in the browser, which can't ask Pi Slicer itself."""
    return StreamingResponse(await watchers.slicer.pieces(_job_id(job_id)), media_type="application/octet-stream")


@app.post("/api/files/{job_id}/project")
async def job_to_project(job_id: str, request: Request):
    """Put a finished file of Pi Slicer in a project: {project, plate} to replace that plate, or {project, stage} for a new one."""
    body = await request.json()
    pid, plate = str(body.get("project")), str(body["plate"]) if body.get("plate") else None
    job = await watchers.slicer.get(f"/api/jobs/{_job_id(job_id)}")
    if job.get("status") != "done":
        raise HTTPException(409, "Pi Slicer isn't done with this file")
    place = projects.split("/".join((str(body.get("stage") or "").replace("/", " ").replace("\\", " ").strip(". ")[:80], pathlib.PurePath(str(job.get("gcode") or "plate.gcode")).name)).lstrip("/"))
    if not place:
        raise HTTPException(409, "Only a G-code file can go in a project")
    if not plate and projects._at(pid, "/".join(place[:-1]), place[-1])[0]:
        raise HTTPException(409, f"{place[-1]} is in that folder already. Pick it under Replaces, or choose another folder.")
    fid, f = await batch.fetch(watchers.slicer, job_id, pid, place, plate, int(job.get("size") or 0))
    return {"id": fid, "title": projects.shown(f), "stage": f["stage"], "material": f["material"]}


@app.get("/api/send/{printer_id}/{job_id}")
async def send_options(printer_id: str, job_id: str):
    return await sender.options(_watch(printer_id), watchers.slicer, watchers.spoolman, _job_id(job_id))


@app.post("/api/send/{printer_id}/{job_id}")
async def send(printer_id: str, job_id: str, request: Request):
    return await sender.send(_watch(printer_id), watchers.slicer, _job_id(job_id), await request.json())


# --- projects -------------------------------------------------------------------------

@app.exception_handler(projects.ProjectError)
async def _project_error(_request, e: projects.ProjectError):
    return JSONResponse({"detail": str(e)}, status_code=409)


def _size(request: Request) -> int:
    """Uploads say their size up front, so a full disk is noticed before the first byte."""
    try:
        return int(request.headers["content-length"])
    except (KeyError, ValueError):
        raise HTTPException(411, "The upload has to say how big it is")


@app.get("/api/projects")
def project_list():
    return {"projects": projects.listing(), "free_gb": round(max(0, projects.free_gb() - config.MIN_FREE_GB))}


@app.post("/api/projects")
async def project_new(request: Request):
    return {"id": projects.create((await request.json()).get("name"))}


@app.get("/api/projects/{pid}")
def project(pid: str):
    return {**projects.detail(pid), "batch": batches.show(pid)}


@app.post("/api/projects/{pid}/plan")
async def project_plan(pid: str, request: Request):
    return projects.plan(pid, await request.json())


@app.put("/api/projects/{pid}/file")
async def project_file(pid: str, path: str, request: Request):
    what = await projects.receive(request.stream(), pid, path, _size(request))
    return {"added": bool(what), "what": what or "same"}


@app.put("/api/projects/{pid}/zip")
async def project_zip(pid: str, request: Request, name: str = ""):
    await projects.receive_zip(request.stream(), pid, _size(request), name)
    return {"ok": True}


@app.post("/api/projects/{pid}/order")
async def project_order(pid: str, request: Request):
    body = await request.json()
    projects.move_stage(pid, str(body.get("stage")), 1 if body.get("by", 1) > 0 else -1)
    return projects.detail(pid)


@app.post("/api/projects/{pid}/delete")
def project_delete(pid: str):
    projects.remove(pid, None)
    batches.forget(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/files/{fid}/printed")
async def project_printed(pid: str, fid: str, request: Request):
    projects.set_printed(pid, fid, bool((await request.json()).get("printed")))
    return {"ok": True}


@app.get("/api/projects/{pid}/files/{fid}/parts")
def project_parts(pid: str, fid: str):
    return {"title": projects.suggest(pid, fid)}


@app.post("/api/projects/{pid}/files/{fid}/name")
async def project_file_name(pid: str, fid: str, request: Request):
    projects.rename(pid, fid, (await request.json()).get("title"))
    return {"ok": True}


@app.post("/api/projects/{pid}/name-by-parts")
def project_name_all(pid: str):
    return projects.name_all(pid)


@app.post("/api/projects/{pid}/files/{fid}/delete")
def project_file_delete(pid: str, fid: str):
    projects.remove(pid, fid)
    return {"ok": True}


@app.get("/api/projects/{pid}/files/{fid}/picture")
def project_picture(pid: str, fid: str):
    if not projects.file(pid, fid)["thumb"]:
        raise HTTPException(404, "This file has no picture")
    return FileResponse(projects.ROOT / pid / "thumbs" / fid, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/api/projects/{pid}/files/{fid}/gcode")
def project_gcode(pid: str, fid: str):
    return _plain(projects.there(pid, fid))


@app.post("/api/projects/{pid}/note")
async def project_note(pid: str, request: Request):
    body = await request.json()
    stage = body.get("stage")
    projects.set_note(pid, None if stage is None else str(stage), body.get("text"))
    return {"ok": True}


@app.get("/api/projects/{pid}/bases.zip")
def project_bases(pid: str):
    return _all_of(pid, "bases", "3mf")


@app.get("/api/projects/{pid}/models.zip")
def project_models(pid: str):
    return _all_of(pid, "models", "stl")


def _all_of(pid: str, on: str, word: str) -> StreamingResponse:
    return StreamingResponse(projects.all_zip(pid, on), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{config.slug(projects.get(pid)["name"], 80)}-{word}.zip"'})


@app.get("/api/projects/{pid}/share")
def project_share(pid: str):
    """What could go along when this project is shared, and what stays here because of your list of words."""
    return share.look(pid)


@app.post("/api/projects/{pid}/share/words")
async def project_share_words(pid: str, request: Request):
    share.set_words(pid, (await request.json()).get("words"))
    return share.look(pid)


@app.post("/api/projects/{pid}/share")
async def project_share_make(pid: str, request: Request):
    """Nothing is sent to anyone: this answers where your own browser can download the zip."""
    key = share.prepare(pid, await request.json())
    return {"path": f"/api/share/{key}/{config.slug(projects.get(pid)['name'], 80)}-project.zip"}


@app.get("/api/share/{key}/{name}")
def project_share_zip(key: str, name: str):
    pid, want = share.ready(key)
    if said := share.look(pid)["name"]:
        raise projects.ProjectError(f"The project's name has \"{said}\" in it, which is on your list of words")
    return StreamingResponse(share.pack(pid, want), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{config.slug(projects.get(pid)["name"], 80)}-project.zip"'})


@app.get("/api/projects/{pid}/batch")
def project_batch(pid: str, folder: str = "", plate: str = "", parts: str = ""):
    """
    What the batch screen shows: the STL files of a folder, and what the guides say about each.
    With plate, to slice that one again: only the STL files in parts (ids with commas between).
    """
    return batch.again(pid, plate, set(parts.split(","))) if plate else batch.look(pid, folder)


@app.post("/api/projects/{pid}/batch")
async def project_batch_start(pid: str, request: Request):
    """Slice what the page laid out. This makes files and prints nothing."""
    return await batches.begin(pid, await request.json())


@app.post("/api/projects/{pid}/batch/{what}")
def project_batch_change(pid: str, what: str):
    if what not in ("stop", "again", "hide"):
        raise HTTPException(404, "No such thing to do with a batch")
    batches.change(pid, what)
    return {"ok": True}


@app.get("/api/slicer/profiles")
async def slicer_profiles():
    return {**await watchers.slicer.get("/api/profiles"), "picks": batches.picks}


@app.get("/api/slicer/temperature")
async def slicer_temperature(machine: str, filament: str):
    """{nozzle}: what a filament profile prints at, for the batch screen to show in the empty box."""
    return {"nozzle": (await watchers.slicer.get(f"/api/temperatures?{urllib.parse.urlencode({'machine': machine, 'filament': filament})}")).get("nozzle")}


@app.put("/api/slicer/profiles")
async def slicer_profile(name: str, request: Request):
    """Hand a slicer profile on to Pi Slicer's library."""
    if _size(request) > 60 * 1024 * 1024:
        raise HTTPException(413, "That's too big for a slicer profile")
    return await watchers.slicer.add_profile(name[-120:], await request.body())


@app.post("/api/projects/{pid}/slice")
async def project_slice(pid: str, request: Request):
    """Nothing is sliced yet: Pi Slicer keeps the files, and its page opens with them for you to choose the rest."""
    body = await request.json()
    try:
        files, counts = projects.to_slice(pid, body.get("parts") or [])
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "How many of each part has to be a number")
    up = await watchers.slicer.take(str(body.get("name") or "")[:120], files, counts)
    return {"pislicer": watchers.slicer.url, "path": f"/?upload={up}"}


def _plain(path: pathlib.Path, save: bool = False) -> FileResponse:
    """
    An uploaded file, as nothing but data. Whatever is in it, a browser that opens this
    address must not run it, so it's never sent as a web page and never guessed at.
    """
    return FileResponse(path, media_type="application/octet-stream", filename=path.name if save else None,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


@app.get("/api/projects/{pid}/{on}/{fid}/file")
def project_other(pid: str, on: str, fid: str, download: int = 0):
    return _plain(projects.there(pid, fid, _other(on)), bool(download) or on != "docs")


@app.post("/api/projects/{pid}/{on}/{fid}/delete")
def project_other_delete(pid: str, on: str, fid: str):
    projects.remove(pid, fid, _other(on))
    return {"ok": True}


def _other(on: str) -> str:
    if on not in ("bases", "models", "docs"):
        raise HTTPException(404, "No such file")
    return on


@app.get("/api/send/{printer_id}/file/{pid}/{fid}")
async def send_file_options(printer_id: str, pid: str, fid: str):
    return await sender.file_options(_watch(printer_id), len(watchers.all) == 1, watchers.spoolman, pid, fid)


@app.post("/api/send/{printer_id}/file/{pid}/{fid}")
async def send_file(printer_id: str, pid: str, fid: str, request: Request):
    return await sender.send_file(_watch(printer_id), len(watchers.all) == 1, pid, fid, await request.json())


@app.get("/api/printfile/{word}/{name}")
def printfile(word: str, name: str):
    path = sender.linked(word, name)
    if not path:
        raise HTTPException(404, "This link has expired")
    return FileResponse(path, media_type="application/octet-stream", filename=name)


# --- time lapses --------------------------------------------------------------------

def _lapse(printer_id: str, lapse_id: str) -> pathlib.Path:
    folder = timelapse.find(printer_id, lapse_id)
    if not folder:
        raise HTTPException(404, "No such time lapse")
    return folder


@app.get("/api/lapses")
def lapses():
    return timelapse.listing()


@app.get("/api/lapses/{printer_id}/{lapse_id}/video")
def video(printer_id: str, lapse_id: str, download: int = 0):
    folder = _lapse(printer_id, lapse_id)
    name = (timelapse._read(folder) or {}).get("video")
    if not name or not (folder / name).is_file():
        raise HTTPException(404, "This one has no video yet")
    return FileResponse(folder / name, media_type="video/mp4", filename=name if download else None)


@app.get("/api/lapses/{printer_id}/{lapse_id}/last.jpg")
def last_still(printer_id: str, lapse_id: str):
    frames = sorted((_lapse(printer_id, lapse_id) / "frames").glob("f*.jpg"))
    if not frames:
        raise HTTPException(404, "No stills yet")
    return FileResponse(frames[-1], media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/lapses/{printer_id}/{lapse_id}/remake")
def remake(printer_id: str, lapse_id: str):
    folder = _lapse(printer_id, lapse_id)
    meta = timelapse._read(folder)
    if not meta or meta["status"] == "recording":
        raise HTTPException(400, "This print is still being recorded")
    if meta["video_state"] in ("waiting", "making"):
        raise HTTPException(400, "Its video is already on the way")
    if meta["frames"] < timelapse.MIN_FRAMES:
        raise HTTPException(400, f"Only {meta['frames']} stills, too few for a video")
    meta["video_state"] = "waiting"
    timelapse._save(folder, meta)
    watchers.videos.add(folder)
    return {"ok": True}


# --- settings -----------------------------------------------------------------------

HIDDEN = "(saved)"        # shown in place of a stored key; sending it back keeps the key


@app.get("/api/settings")
def get_settings():
    cfg = config.load()
    return {**cfg, "pislicer_password": HIDDEN if cfg["pislicer_password"] else "",
            "printers": [{**p, "api_key": HIDDEN if p["api_key"] else ""} for p in cfg["printers"]]}


@app.post("/api/settings")
async def post_settings(request: Request):
    body = await request.json()
    old = config.load()
    keys = {p["id"]: p["api_key"] for p in old["printers"]}
    try:
        for p in body.get("printers") or []:
            if p.get("api_key") == HIDDEN:
                p["api_key"] = keys.get(p.get("id"), "")
        if body.get("pislicer_password") == HIDDEN:
            body["pislicer_password"] = old["pislicer_password"]
        config.save(body)
    except (ValueError, AttributeError, TypeError) as e:
        raise HTTPException(400, str(e))
    await watchers.reload()
    return get_settings()


# --- the page -------------------------------------------------------------------------

# The browser's own lock, behind the cleaning that app/static/docs.js does: only scripts from
# this app run, so a script inside an uploaded .md file could not, even if one got through.
# Pictures may come from https addresses, as in any README, but not from plain http ones:
# those are mostly devices on your own network, and some of them do things when asked.
CSP = ("default-src 'self'; script-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https:; object-src 'none'; base-uri 'none'; form-action 'none'")


@app.get("/")
def index():
    page = (STATIC / "index.html").read_text(encoding="utf-8").replace("{version}", VERSION)     # so an update never runs with old scripts
    return HTMLResponse(page, headers={"Cache-Control": "no-cache", "Content-Security-Policy": CSP})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
