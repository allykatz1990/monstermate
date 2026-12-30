"""
camera.py: one camera, many viewers.

A small ESP32 camera (ESPHome's esp32_camera_web_server) can feed only ONE
viewer per address. Open it in FDM Monster on the PC and the phone gets nothing.
Relay opens a single connection to the camera and passes every picture on to
everyone who is watching. It connects only while somebody watches, so the camera
can idle the rest of the time.

still() gets one picture for the time lapse, from the camera's own snapshot
address, which works while the stream is being watched.
"""
import asyncio
import time

import httpx

BOUNDARY = "monstermate"
MAX_JPEG = 8 * 1024 * 1024        # anything bigger isn't a camera picture
LINGER = 10                       # keep the camera connected this long after the last viewer


def is_jpeg(data: bytes) -> bool:
    """A whole JPEG: right first bytes, and the end marker is there (not cut off)."""
    return len(data) > 500 and data[:2] == b"\xff\xd8" and b"\xff\xd9" in data[-64:]


class Splitter:
    """Cuts an MJPEG byte stream into pictures, with or without Content-Length lines."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        self.buf += chunk
        out = []
        while True:
            start = self.buf.find(b"\xff\xd8\xff")
            if start < 0:
                del self.buf[:-2]                     # keep a possibly split marker
                return out
            size = self._length_before(start)
            if size:
                if len(self.buf) < start + size:
                    break
                end = start + size
            else:
                # No length given: a picture ends where the next part begins.
                m = self.buf.find(b"\xff\xd9\r\n--", start)
                if m < 0:
                    break
                end = m + 2
            out.append(bytes(self.buf[start:end]))
            del self.buf[:end]
        if len(self.buf) > MAX_JPEG:                  # never grow without end on a broken stream
            self.buf.clear()
        return out

    def _length_before(self, start: int) -> int:
        head = bytes(self.buf[max(0, start - 300):start]).lower()
        i = head.rfind(b"content-length:")
        if i < 0:
            return 0
        digits = head[i + 15:].split(b"\r\n", 1)[0].strip()
        n = int(digits) if digits.isdigit() else 0
        return n if 0 < n <= MAX_JPEG else 0


class Relay:
    def __init__(self, stream_url: str, snapshot_url: str):
        self.stream_url, self.snapshot_url = stream_url, snapshot_url
        self.viewers = 0
        self.frame: bytes | None = None      # latest picture
        self.frame_at = 0.0                  # when it came (monotonic clock)
        self.count = 0                       # pictures so far; viewers wait for it to change
        self.error = ""
        self._new = asyncio.Condition()
        self._task: asyncio.Task | None = None
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(8, read=15), trust_env=False)

    async def close(self):
        if self._task:
            self._task.cancel()
        await self.http.aclose()

    # --- the single connection to the camera ---------------------------------

    async def _pull(self):
        """Runs while someone is watching. Reconnects by itself if the camera drops."""
        idle_since = None
        while True:
            if self.viewers:
                idle_since = None
            else:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since > LINGER:
                    return
            try:
                split = Splitter()
                async with self.http.stream("GET", self.stream_url) as r:
                    r.raise_for_status()
                    async for chunk in r.aiter_raw():
                        for pic in split.feed(chunk):
                            async with self._new:
                                self.frame, self.frame_at = pic, time.monotonic()
                                self.count += 1
                                self.error = ""
                                self._new.notify_all()
                        if not self.viewers:
                            idle_since = idle_since or time.monotonic()
                            if time.monotonic() - idle_since > LINGER:
                                return
                        else:
                            idle_since = None
            except httpx.HTTPError as e:
                self.error = f"The camera isn't answering ({e.__class__.__name__})"
            await asyncio.sleep(3)

    def _start(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._pull())

    async def _next(self, after: int, timeout: float) -> bytes | None:
        """The first picture newer than number `after`, or None if none comes in time."""
        try:
            async with asyncio.timeout(timeout):
                async with self._new:
                    await self._new.wait_for(lambda: self.count > after)
                    return self.frame
        except TimeoutError:
            return None

    # --- for the web page and FDM Monster --------------------------------------

    async def first(self) -> bytes | None:
        """Start (or join) the stream and wait for a picture. None = camera offline."""
        self.viewers += 1
        try:
            self._start()
            if self.frame and time.monotonic() - self.frame_at < 5:
                return self.frame
            return await self._next(self.count, 12)
        finally:
            self.viewers -= 1

    async def watch(self, first: bytes):
        """Endless multipart body for one viewer."""
        self.viewers += 1
        try:
            self._start()
            seen, pic = self.count, first
            yield f"--{BOUNDARY}\r\n".encode()
            while True:
                # The boundary is sent right AFTER each picture. Browsers draw a
                # picture only when they see the boundary behind it, and at one
                # picture a second they would otherwise always be a second late.
                yield (f"Content-Type: image/jpeg\r\nContent-Length: {len(pic)}\r\n\r\n".encode()
                       + pic + f"\r\n--{BOUNDARY}\r\n".encode())
                new = None
                while new is None:
                    self._start()
                    new = await self._next(seen, 10)
                    if new is None:
                        new = self.frame          # camera away: repeat the last picture so the
                        break                     # viewer stays connected and a gone viewer is noticed
                seen, pic = self.count, new
        finally:
            self.viewers -= 1

    # --- for the time lapse ------------------------------------------------------

    async def still(self) -> bytes:
        """One fresh picture. Raises RuntimeError with a plain reason if there is none."""
        why = "no camera address is set"
        if self.snapshot_url:
            try:
                r = await self.http.get(self.snapshot_url)
                r.raise_for_status()
                if is_jpeg(r.content):
                    return r.content
                why = "the camera sent a broken picture"
            except httpx.HTTPError as e:
                why = f"the camera didn't answer ({e.__class__.__name__})"
        if self.stream_url:                       # no snapshot address, or it failed: use the stream
            pic = await self.first()
            if pic and is_jpeg(pic):
                return pic
        raise RuntimeError(why)
