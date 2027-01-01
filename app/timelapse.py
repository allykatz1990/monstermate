"""
timelapse.py: one still per layer while a print runs, a video when it ends.

Every print gets its own folder:

    data/timelapses/<printer>/<date>_<time>_<file>/
        meta.json       what was printed, how it ended, how many stills
        frames/         f000001_L0001.jpg, f000002_L0002.jpg, ...
        <name>.mp4      the video

The stills are always kept, so a video can be made again (or edited by hand)
later. Prints that failed or were cancelled keep what they have and get a video
too. meta.json is saved after every still: if the Pi restarts in the middle of a
print, the same folder is picked up again.
"""
import asyncio
import datetime
import json
import os
import pathlib
import re
import shutil
import signal
import time
import traceback

import imageio_ffmpeg

from . import config
from .moonraker import BUSY

MIN_FRAMES = 5                 # fewer stills than this don't make a video

# How a print ended -> the word we save. Kobras say "cancelled"; Klipper says
# "cancelled" or "error"; "standby" means it went back to idle without telling.
ENDINGS = {"complete": "complete", "cancelled": "cancelled", "error": "failed", "standby": "stopped"}


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _save(folder: pathlib.Path, meta: dict) -> None:
    tmp = folder / "meta.tmp"
    tmp.write_text(json.dumps(meta, indent=2))
    tmp.replace(folder / "meta.json")


def _read(folder: pathlib.Path) -> dict | None:
    try:
        return json.loads((folder / "meta.json").read_text())
    except (OSError, ValueError):
        return None


def _cut_off(meta: dict, file: str, layer: int | None) -> bool:
    """Did this time lapse stop in the middle of a print that could go on at this layer?"""
    ended = meta.get("ended")
    if meta["status"] not in ("recording", "stopped", "failed") or file != meta["file"]:
        return False
    if ended and datetime.datetime.now().astimezone() - datetime.datetime.fromisoformat(ended) > datetime.timedelta(days=1):
        return False
    at = meta.get("layer") or 0
    return at > 1 and bool(layer) and layer >= at - 3 and at < (meta.get("layers") or float("inf"))


class Recorder:
    """Takes the stills for one printer. on_status() is called after every poll."""

    def __init__(self, printer_id: str, relay, videos: "VideoQueue"):
        self.id, self.relay, self.videos = printer_id, relay, videos
        self.root = config.TIMELAPSE_DIR / printer_id
        self.folder: pathlib.Path | None = None        # the print being recorded now
        self.meta: dict = {}
        self.last_still = 0.0                          # monotonic clock
        self.seen_at = time.monotonic()                # when this print was first seen
        self.problem = ""                              # shown on the page
        try:
            self._rejoin()
        except Exception:           # noqa: BLE001 - a nicety: two time lapses are better than none
            traceback.print_exc()
        self._resume()

    # --- after a restart -----------------------------------------------------------

    def _resume(self):
        """Pick up a print that was being recorded when the app stopped."""
        if not self.root.is_dir():
            return
        for folder in sorted(self.root.iterdir(), reverse=True):
            meta = _read(folder)
            if not meta:
                continue
            if meta["status"] == "recording":
                if self.folder is None:
                    self.folder, self.meta = folder, meta
                else:                                  # an older leftover: close it
                    self._close(folder, meta, "stopped")
            elif meta["video_state"] in ("waiting", "making"):
                self.videos.add(folder)                # the app stopped before its video was done

    def _rejoin(self):
        """
        Up to 0.6.0 a print that went on after a power cut got a second time lapse. Found at
        the start, two that follow each other are put together again, if the second one clearly is the rest
        of the first: same file, and every still from where the first one stopped, or higher.
        """
        folders = [(f, m) for f in sorted(self.root.iterdir(), reverse=True)[:6] if (m := _read(f))] if self.root.is_dir() else []
        for (new, later), (old, first) in zip(folders, folders[1:]):
            if self._join(new, later, old, first):
                return

    @staticmethod
    def _join(new: pathlib.Path, later: dict, old: pathlib.Path, first: dict) -> bool:
        stills = sorted((new / "frames").glob("f*.jpg"))
        layers = [n for f in stills if (m := re.search(r"_L(\d+)$", f.stem)) and (n := int(m[1]))]      # 0 is from while it heated up
        if not layers or not _cut_off(first, later["file"], min(layers)) or later["started"] < (first["ended"] or ""):
            return False
        n = max((int(f.name[1:7]) for f in (old / "frames").glob("f*.jpg")), default=0)
        for i, f in enumerate(stills, 1):                    # a second name for the same picture first: nothing is lost if this stops halfway
            to = old / "frames" / f"f{n + i:06d}{f.name[7:]}"
            to.unlink(missing_ok=True)
            try:
                os.link(f, to)
            except OSError:                                  # a disk that knows no second names
                shutil.copy2(f, to)
        before = first.get("seconds_before", 0) + first["seconds"]
        ran = (datetime.datetime.fromisoformat(later["ended"] or _now()) - datetime.datetime.fromisoformat(later["started"])).total_seconds()
        first.update({k: later[k] for k in ("status", "ended", "layer", "layers", "seconds")}, frames=first["frames"] + later["frames"],
                     missed=first["missed"] + later["missed"], seconds_before=before if later["seconds"] <= ran + 60 else 0,      # see _count_time
                     video=None, video_error="", video_state="none" if later["status"] == "recording" else "waiting")
        _save(old, first)
        shutil.rmtree(new)                                   # all its stills are in the older folder now
        return True

    def _same_print(self, st: dict) -> bool:
        """Is the running print the one in self.folder, and not a new start of the same file?"""
        if st["file"] != self.meta["file"]:
            return False
        if st["seconds"] + 30 < self.meta.get("seconds", 0):       # the print clock went back
            return False
        # The layer number went back too. Not judged in the first two minutes: a printer
        # may still show the last print's final layer while it heats up for this one.
        return not (self.meta.get("seconds", 0) > 120 and st["layer"]
                    and st["layer"] + 2 < (self.meta.get("layer") or 0))

    # --- called after every poll -----------------------------------------------------

    async def on_status(self, st: dict, enabled: bool = True):
        if not st.get("online"):
            return                              # printer off or restarting: wait, don't close anything
        if self.folder and st["state"] in BUSY and not self._same_print(st):
            if self._after_power_cut(self.meta, st):
                self._go_on(self.folder, self.meta, st)
            else:
                self._finish("stopped")         # missed the end of the old print
        if st["state"] in BUSY:
            if self.folder is None:
                if not enabled or not st["file"]:
                    return
                self._begin(st)
            if st["state"] == "printing" and enabled:
                await self._maybe_still(st)
        elif self.folder:
            if st["state"] == "complete":
                await self._still(st)           # one last picture of the finished part
            self._finish(ENDINGS.get(st["state"], "stopped"))

    @staticmethod
    def _after_power_cut(meta: dict, st: dict) -> bool:
        """
        The printer lost power and now goes on with the same print. Its clock starts at zero
        then, but the layer and the share that's done are where they were. A print that really
        starts anew has no share done, even if the printer still shows the old layer.
        """
        return _cut_off(meta, st["file"], st["layer"]) and st["progress"] > max(0.005, meta.get("progress", 0) - 0.03)

    def _go_on(self, folder: pathlib.Path, meta: dict, st: dict):
        """More stills into the same folder. The time before the cut is kept beside the printer's new clock."""
        meta.update(status="recording", ended=None, video=None, video_state="none", video_error="",
                    seconds_before=meta.get("seconds_before", 0) + meta["seconds"], seconds=st["seconds"], went_on=time.time())
        self.folder, self.meta = folder, meta
        self.seen_at, self.last_still, self.problem = time.monotonic(), 0.0, ""
        _save(folder, meta)

    def _begin(self, st: dict):
        # A printer that came back from a power cut is idle until someone says "resume", and
        # that closed its time lapse. Going on with the print opens it again.
        last = max((f for f in self.root.iterdir() if f.is_dir()), default=None) if self.root.is_dir() else None
        if last and (meta := _read(last)) and self._after_power_cut(meta, st):
            return self._go_on(last, meta, st)
        started = datetime.datetime.now()
        base = f"{started:%Y-%m-%d_%H%M}_{config.slug(pathlib.PurePosixPath(st['file']).stem)}"
        folder, n = self.root / base, 2
        while folder.exists():
            folder, n = self.root / f"{base}-{n}", n + 1
        (folder / "frames").mkdir(parents=True)
        self.folder = folder
        self.meta = {"file": st["file"], "started": _now(), "ended": None, "status": "recording",
                     "layer": None, "layers": st["layers"], "seconds": st["seconds"],
                     "frames": 0, "missed": 0, "video": None, "video_state": "none", "video_error": ""}
        self.seen_at, self.last_still, self.problem = time.monotonic(), 0.0, ""
        _save(folder, self.meta)

    def _count_time(self):
        """
        After a power cut a printer's clock starts at zero, but some (the Kobra S1) set it to the
        whole time again once they've heated up. Then it can't have run that long since the cut,
        and the time from before must not be added a second time.
        """
        if self.meta.get("seconds_before") and self.meta["seconds"] > time.time() - self.meta.get("went_on", 0) + 60:
            self.meta["seconds_before"] = 0

    async def _maybe_still(self, st: dict):
        """Decide whether this moment deserves a still."""
        now = time.monotonic()
        waited = now - self.last_still if self.last_still else float("inf")
        layer = st["layer"]
        if layer:                                           # 1 or more: the printer counts layers
            due = layer != self.meta["layer"] or waited >= config.MAX_GAP
        elif self.meta["layer"]:                            # it counted before and stopped
            due = waited >= config.MAX_GAP
        else:                                               # still heating, or it never counts layers
            due = (now - self.seen_at >= config.NO_LAYER_WAIT or st["seconds"] >= config.NO_LAYER_WAIT) \
                and waited >= config.NO_LAYER_INTERVAL
        self.meta.update(seconds=st["seconds"], progress=st["progress"])
        self._count_time()
        if due:
            await self._still(st)

    async def _still(self, st: dict):
        """Take one still and save it. A failure is counted and the print goes on."""
        free = shutil.disk_usage(self.root).free / 1e9
        if free < config.MIN_FREE_GB:
            self.problem = f"Stopped taking stills: only {free:.1f} GB of disk left"
            return
        try:
            try:
                pic = await self.relay.still()
            except RuntimeError:
                await asyncio.sleep(2)                       # a busy camera is often fine a moment later
                pic = await self.relay.still()
        except RuntimeError as e:
            self.meta["missed"] += 1
            self.problem = f"Missed a still: {e}"
        else:
            self.meta["frames"] += 1
            name = f"f{self.meta['frames']:06d}_L{st['layer'] or 0:04d}.jpg"
            (self.folder / "frames" / name).write_bytes(pic)
            self.problem = ""
        # A missed layer isn't tried again: the next layer comes soon enough, and
        # retrying every poll would hammer a camera that is already struggling.
        self.last_still = time.monotonic()
        self.meta.update(layer=st["layer"] or self.meta["layer"], layers=st["layers"] or self.meta["layers"],
                         seconds=st["seconds"] or self.meta["seconds"])
        _save(self.folder, self.meta)

    def _finish(self, status: str):
        folder, meta = self.folder, self.meta
        self.folder, self.meta, self.problem = None, {}, ""
        self._close(folder, meta, status)

    def _close(self, folder: pathlib.Path, meta: dict, status: str):
        if not meta["frames"]:                               # nothing recorded (cancelled while heating)
            shutil.rmtree(folder)                            # a folder this app made, with no stills in it
            return
        enough = meta["frames"] >= MIN_FRAMES
        meta.update(status=status, ended=_now(), video_state="waiting" if enough else "short")
        _save(folder, meta)
        if enough:
            self.videos.add(folder)

    def live(self) -> dict | None:
        if not self.folder:
            return None
        return {"id": self.folder.name, "frames": self.meta["frames"], "missed": self.meta["missed"],
                "problem": self.problem, "seconds_before": self.meta.get("seconds_before", 0)}


class VideoQueue:
    """Makes videos one at a time, at the lowest priority, so Plex and prints don't notice."""

    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue()
        self.waiting: set = set()

    def add(self, folder: pathlib.Path):
        if folder not in self.waiting:
            self.waiting.add(folder)
            self.queue.put_nowait(folder)

    async def run(self):
        while True:
            folder = await self.queue.get()
            self.waiting.discard(folder)
            meta = _read(folder)
            if not meta or meta["status"] == "recording":     # it went on meanwhile, so its video comes at the end
                continue
            meta.update(video_state="making", video_error="")
            _save(folder, meta)
            try:
                meta["video"] = await self._make(folder, meta)
                meta["video_state"] = "ready"
            except Exception as e:      # noqa: BLE001 - one bad video must not stop the next one
                meta.update(video_state="error", video_error=str(e)[-400:])
            if (_read(folder) or meta)["status"] != "recording":
                _save(folder, meta)

    @staticmethod
    async def _make(folder: pathlib.Path, meta: dict) -> str:
        """ffmpeg: stills in, mp4 out. Returns the file name."""
        frames = len(list((folder / "frames").glob("f*.jpg")))
        # Short prints play slower, so a 60-layer print isn't over in 2 seconds.
        rate = min(config.VIDEO_FPS, max(5.0, frames / 10))
        h = config.VIDEO_HEIGHT // 2 * 2
        w = h * 16 // 9 // 2 * 2
        # Fit inside a 16:9 frame at most, keep the camera's own shape, even sizes
        # (H.264 needs them), and hold the last picture for two seconds.
        look = (f"scale='min({w},iw)':'min({h},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,"
                "setsar=1,tpad=stop_mode=clone:stop_duration=2,format=yuv420p")
        name = f"{folder.name}_{meta['status']}.mp4"
        tmp = folder / "making.mp4"
        cmd = ["nice", "-n", "19", imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
               "-framerate", f"{rate:g}", "-pattern_type", "glob", "-i", "frames/f*.jpg",
               "-vf", look, "-r", f"{config.VIDEO_FPS:g}",
               # One thread and a short look-ahead keep memory small: this Pi shares
               # 4 GB with a lot of other apps, and nobody is waiting for the video.
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "1",
               "-x264-params", "rc-lookahead=10:ref=2", "-movflags", "+faststart", str(tmp)]
        p = await asyncio.create_subprocess_exec(*cmd, cwd=folder, stdin=asyncio.subprocess.DEVNULL,
                                                 stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await p.communicate()
        except asyncio.CancelledError:                # the app is stopping: don't leave ffmpeg behind
            p.send_signal(signal.SIGTERM)
            raise
        if p.returncode or not tmp.exists():
            tmp.unlink(missing_ok=True)
            raise RuntimeError(err.decode(errors="replace").strip() or f"ffmpeg stopped ({p.returncode})")
        for old in folder.glob("*_*.mp4"):            # an earlier version of this same video
            old.unlink()
        os.replace(tmp, folder / name)
        return name


# --- the list on the page ---------------------------------------------------------

def find(printer_id: str, lapse_id: str) -> pathlib.Path | None:
    """The folder for one time lapse. Only real folder names match, so '../' goes nowhere."""
    root = config.TIMELAPSE_DIR / config.slug(printer_id)
    if not root.is_dir():
        return None
    return next((f for f in root.iterdir() if f.name == lapse_id and f.is_dir()), None)


def listing(limit: int = 100) -> list[dict]:
    """Every time lapse, newest first."""
    out = []
    for root in config.TIMELAPSE_DIR.iterdir() if config.TIMELAPSE_DIR.is_dir() else []:
        for folder in root.iterdir() if root.is_dir() else []:
            meta = _read(folder)
            if meta:
                out.append({**meta, "seconds": meta["seconds"] + meta.get("seconds_before", 0), "id": folder.name, "printer": root.name})
    out.sort(key=lambda m: m["id"], reverse=True)
    return out[:limit]
