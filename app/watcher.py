"""
watcher.py: one small loop per printer.

Ask the printer for its state, tell the time lapse about it, sleep. The page and
FDM Monster never cause extra requests to the printer: they are shown the answer
this loop got last.
"""
import asyncio
import time
import traceback
from urllib.parse import urlparse

from . import addons, config, projects
from .camera import Relay
from .lan import Lan
from .moonraker import BUSY, Printer
from .timelapse import Recorder, VideoQueue


class Watch:
    """Everything that belongs to one printer."""

    def __init__(self, cfg: dict, videos: VideoQueue):
        self.cfg = cfg
        self.printer = Printer(cfg)
        self.lan = Lan(urlparse(cfg["url"]).hostname)       # only used to send a project file to a Kobra
        self.relay = Relay(cfg["stream_url"], cfg["snapshot_url"])
        self.recorder = Recorder(cfg["id"], self.relay, videos)
        self.status = {"online": False, "state": "starting"}
        self.checked = 0.0
        self.ace: dict | None = None        # the last look at the filament changer
        self.ace_drop: dict | None = None   # when it stopped answering, kept until the next print
        self._ace_at = 0.0
        self.sending = asyncio.Lock()       # one send at a time (sender.py)
        self.hold_until = 0.0               # no new start before this moment (sender.py)
        self.task: asyncio.Task | None = None
        self._recording: asyncio.Task | None = None

    async def run(self):
        while True:
            try:
                ask_ace = time.time() - self._ace_at >= config.POLL_ACE
                before = self.status
                status = await self.printer.status(ace=ask_ace)
                self.checked = time.time()
                if ask_ace and status["online"]:
                    self._ace_at = self.checked
                    self._on_ace(status.pop("ace"), status)
                self.status = status
                projects.follow(self.cfg["id"], status)     # checks off a project's file when its print is done
                if status["state"] == "printing" and before["state"] not in ("printing", "paused", "offline", "starting"):
                    self.ace_drop = self.ace_drop if self.ace and not self.ace["connected"] else None
                # The time lapse runs beside this loop: a camera that hangs must not hold
                # up the printer's state or the ACE warning. While a still is being
                # taken this state is skipped; the next one is a few seconds away.
                if self._recording is None or self._recording.done():
                    self._recording = asyncio.create_task(self._record(self.status))
            except Exception:       # noqa: BLE001 - a bug here must never end the loop mid-print
                traceback.print_exc()
            if not self.status["online"]:
                # During a recording, come back quickly: it may only be a Wi-Fi blip.
                await asyncio.sleep(config.POLL_IDLE if self.recorder.folder else config.POLL_OFFLINE)
            else:
                await asyncio.sleep(config.POLL_PRINTING if self.status["state"] in BUSY else config.POLL_IDLE)

    async def _record(self, status: dict):
        try:
            await self.recorder.on_status(status, self.cfg["timelapse"] and self.has_camera)
        except Exception:           # noqa: BLE001 - logged, and the next status is a new chance
            traceback.print_exc()

    def _on_ace(self, new: dict | None, status: dict):
        """
        Keep the slots, and notice the ACE dropping out. Rinkhals then reports it
        as disabled, with every slot empty. The slots from before are kept, so the
        page can still say what should be in them.
        """
        old = self.ace
        if new and not new["connected"] and old:
            new["gates"] = old["gates"]
            if old["connected"]:
                self.ace_drop = {"at": time.time(), "back": None, "layer": status.get("layer"),
                                 "printing": status["state"] in BUSY}
        if new and new["connected"] and self.ace_drop and not self.ace_drop["back"]:
            self.ace_drop["back"] = time.time()
        self.ace = new

    @property
    def has_camera(self) -> bool:
        return bool(self.cfg["stream_url"] or self.cfg["snapshot_url"])

    async def close(self):
        for t in (self.task, self._recording):
            if t:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
        await self.relay.close()
        await self.printer.close()


class Watchers:
    """All printers. reload() is called after the settings change."""

    def __init__(self):
        self.videos = VideoQueue()
        self.all: dict[str, Watch] = {}
        self.slicer = addons.PiSlicer("")
        self.spoolman = addons.Spoolman("")
        self._video_task: asyncio.Task | None = None

    async def reload(self):
        if self._video_task is None:
            self._video_task = asyncio.create_task(self.videos.run())
        cfg = config.load()
        if not cfg["looked_around"]:        # once: find Pi Slicer and Spoolman on this machine
            found = await addons.look_around()
            cfg = config.save({**cfg, **{k: v for k, v in found.items() if not cfg[k]}, "looked_around": True})
        if (self.slicer.url, self.slicer.password) != (cfg["pislicer_url"], cfg["pislicer_password"]):
            await self.slicer.close()
            self.slicer = addons.PiSlicer(cfg["pislicer_url"], cfg["pislicer_password"])
        if self.spoolman.url != cfg["spoolman_url"]:
            await self.spoolman.close()
            self.spoolman = addons.Spoolman(cfg["spoolman_url"])
        wanted = {p["id"]: p for p in cfg["printers"]}
        for pid in list(self.all):
            if wanted.get(pid) != self.all[pid].cfg:           # removed or changed
                await self.all.pop(pid).close()
        for pid, cfg in wanted.items():
            if pid not in self.all:
                w = self.all[pid] = Watch(cfg, self.videos)
                w.task = asyncio.create_task(w.run())

    async def close(self):
        for w in self.all.values():
            await w.close()
        self.all.clear()
        await self.slicer.close()
        await self.spoolman.close()
        if self._video_task:
            self._video_task.cancel()
            await asyncio.gather(self._video_task, return_exceptions=True)
