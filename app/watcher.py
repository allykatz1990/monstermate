"""
watcher.py: one small loop per printer.

Ask the printer for its state, tell the time lapse about it, sleep. The page and
FDM Monster never cause extra requests to the printer: they are shown the answer
this loop got last.
"""
import asyncio
import time
import traceback

from . import config
from .camera import Relay
from .moonraker import BUSY, Printer
from .timelapse import Recorder, VideoQueue


class Watch:
    """Everything that belongs to one printer."""

    def __init__(self, cfg: dict, videos: VideoQueue):
        self.cfg = cfg
        self.printer = Printer(cfg)
        self.relay = Relay(cfg["stream_url"], cfg["snapshot_url"])
        self.recorder = Recorder(cfg["id"], self.relay, videos)
        self.status = {"online": False, "state": "starting"}
        self.checked = 0.0
        self.task: asyncio.Task | None = None

    async def run(self):
        while True:
            try:
                self.status = await self.printer.status()
                self.checked = time.time()
                await self.recorder.on_status(self.status, self.cfg["timelapse"] and self.has_camera)
            except Exception:       # noqa: BLE001 - a bug here must never end the loop mid-print
                traceback.print_exc()
            if not self.status["online"]:
                # During a recording, come back quickly: it may only be a Wi-Fi blip.
                await asyncio.sleep(config.POLL_IDLE if self.recorder.folder else config.POLL_OFFLINE)
            else:
                await asyncio.sleep(config.POLL_PRINTING if self.status["state"] in BUSY else config.POLL_IDLE)

    @property
    def has_camera(self) -> bool:
        return bool(self.cfg["stream_url"] or self.cfg["snapshot_url"])

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.relay.close()
        await self.printer.close()


class Watchers:
    """All printers. reload() is called after the settings change."""

    def __init__(self):
        self.videos = VideoQueue()
        self.all: dict[str, Watch] = {}
        self._video_task: asyncio.Task | None = None

    async def reload(self):
        if self._video_task is None:
            self._video_task = asyncio.create_task(self.videos.run())
        wanted = {p["id"]: p for p in config.load()["printers"]}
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
        if self._video_task:
            self._video_task.cancel()
            await asyncio.gather(self._video_task, return_exceptions=True)
