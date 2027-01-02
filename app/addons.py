"""
addons.py: Pi Slicer and Spoolman, both optional.

Pi Slicer (github.com/allykatz1990/pislicer) already knows how to start a print
on an Anycubic Kobra from a chosen ACE slot, with leveling, flow calibration and
drying. For Pi Slicer's own files MonsterMate calls Pi Slicer's API. Project files
use a copy of its LAN Mode code (lan.py), because Pi Slicer can't send those.

Spoolman (github.com/Donkie/Spoolman) knows the spools. SpoolTag and Rinkhals
tie each ACE slot to a Spoolman spool number, which the printer reports.
"""
import contextlib
import json
import os
import re
import time

import httpx


class AddonError(Exception):
    """A problem worth showing as it is."""


class Away(AddonError):
    """Nothing was listening, so nothing was done. Asking again later is fine."""


class NoAnswer(AddonError):
    """The message went out and no answer came: it may or may not have worked."""


class PiSlicer:
    def __init__(self, url: str, password: str = ""):
        self.url, self.password = url, password
        # A send can take a while: the printer downloads the whole file first.
        # On one machine, Pi Slicer learns from this where MonsterMate is, and its page can link here (0.6.0).
        here = httpx.URL(url or "http://unset").host in ("localhost", "127.0.0.1", "::1")
        self.http = httpx.AsyncClient(base_url=url or "http://unset", timeout=httpx.Timeout(20, read=150), trust_env=False,
                                      headers={"X-MonsterMate-Port": os.getenv("PORT", "8095")} if here else None)
        self._materials = (0.0, {})

    async def close(self):
        await self.http.aclose()

    async def _call(self, method: str, path: str, **kw) -> httpx.Response:
        if not self.url:
            raise AddonError("Pi Slicer's address isn't set (Settings)")
        try:
            r = await self.http.request(method, path, **kw)
            if r.status_code == 401:               # it has a password: log in once, then ask again
                if not self.password:
                    raise AddonError("Pi Slicer wants its password (Settings)")
                await self.http.post("/login", data={"password": self.password})      # sets a cookie
                r = await self.http.request(method, path, **kw)
                if r.status_code == 401:
                    raise AddonError("Pi Slicer didn't accept the password (Settings)")
        except httpx.ReadTimeout:
            raise NoAnswer("Pi Slicer took too long to answer. Look at the printer before you try again.")
        except httpx.HTTPError:
            raise Away("Pi Slicer isn't answering")
        if r.is_error:
            try:
                raise AddonError(str(r.json()["detail"]))
            except (ValueError, KeyError, TypeError):
                raise AddonError(f"Pi Slicer answered with an error ({r.status_code})")
        return r

    async def get(self, path: str):
        return (await self._call("GET", path)).json()

    async def post(self, path: str, body: dict):
        return (await self._call("POST", path, json=body)).json()

    async def raw(self, path: str) -> bytes:
        return (await self._call("GET", path)).content

    async def add_profile(self, name: str, raw: bytes) -> dict:
        """Put a slicer profile in Pi Slicer's library: one preset (JSON) or a bundle (zip)."""
        return (await self._call("POST", "/api/profiles/upload", files={"file": (name, raw)})).json()

    async def material(self, filament: str) -> str:
        """The material of one of Pi Slicer's filament profiles, like PETG. '' if unknown."""
        when, known = self._materials
        if filament not in known or time.time() - when > 300:
            known = {f.get("name"): str(f.get("material") or "").upper()
                     for f in (await self.get("/api/profiles")).get("filament") or []}
            self._materials = (time.time(), known)
        return known.get(filament, "")

    async def download(self, job_id: str, to) -> None:
        """Save a job's G-code to the open file `to`, in pieces: these can be over 100 MB."""
        await self._call("GET", f"/api/jobs/{job_id}")           # logs in if needed, and checks it exists
        try:
            async with self.http.stream("GET", f"/api/jobs/{job_id}/download") as r:
                r.raise_for_status()
                async for piece in r.aiter_bytes(1 << 18):
                    to.write(piece)
        except httpx.HTTPError:
            raise AddonError("Pi Slicer didn't hand over the file")

    async def take(self, name: str, files: list, counts: list[dict]) -> str:
        """
        Hand over the STL files of one plate. Answers the number its page opens them with.
        files: [(name, path)], counts: [{as_is, mirrored}] in the same order, or for a plate that
        is laid out already [{at: [{x, y, spin}], settings}] (Pi Slicer 0.5.0, its layout.py).
        """
        await self._call("GET", "/api/features")                 # logs in first: a file can only be sent once
        with contextlib.ExitStack() as opened:
            parts = [("files", (n, opened.enter_context(open(path, "rb")), "model/stl")) for n, path in files]
            try:
                r = await self.http.post("/api/plate", files=parts, data={"plan": json.dumps({"name": name, "parts": counts})})
                if r.status_code in (404, 405):                  # Pi Slicer before 0.4.0 takes one model, and only as it is
                    if len(files) > 1 or counts[0]["mirrored"]:
                        raise AddonError("Pi Slicer needs its 0.4.0 update first, to take several parts or a mirrored one")
                    parts[0][1][1].seek(0)
                    r = await self.http.post("/api/upload", files=[("file", parts[0][1])])
                if r.is_error:
                    raise AddonError(f"Pi Slicer didn't take the files: {_why(r)}")
                up = str(r.json()["upload_id"])
            except httpx.HTTPError:
                raise Away("Pi Slicer isn't answering")
            except (ValueError, KeyError, TypeError):
                raise AddonError("Pi Slicer gave an answer that makes no sense here")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", up):
            raise AddonError("Pi Slicer gave an answer that makes no sense here")
        return up

    async def pieces(self, job_id: str):
        """The same file for someone who wants to read along. Errors come before the first piece."""
        await self._call("GET", f"/api/jobs/{job_id}")
        r = await self.http.send(self.http.build_request("GET", f"/api/jobs/{job_id}/download"), stream=True)
        if r.is_error:
            await r.aclose()
            raise AddonError("Pi Slicer didn't hand over the file")

        async def run():
            try:
                async for piece in r.aiter_bytes(1 << 18):
                    yield piece
            finally:
                await r.aclose()
        return run()


def _why(r: httpx.Response) -> str:
    try:
        return str(r.json()["detail"])
    except (ValueError, KeyError, TypeError):
        return f"error {r.status_code}"


class Spoolman:
    """Spools by number, asked for at most once a minute."""

    def __init__(self, url: str):
        self.url = url
        self.http = httpx.AsyncClient(base_url=url or "http://unset", timeout=4, trust_env=False)
        self.spools: dict[int, dict] = {}
        self.error = ""
        self._asked = 0.0

    async def close(self):
        await self.http.aclose()

    async def get(self, max_age: float = 60) -> dict[int, dict]:
        if not self.url or time.time() - self._asked < max_age:
            return self.spools
        self._asked = time.time()
        try:
            r = await self.http.get("/api/v1/spool", params={"allow_archived": "false"})
            r.raise_for_status()
            self.spools = {s["id"]: _spool(s) for s in r.json()}
            self.error = ""
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            self.error = "Spoolman isn't answering"           # the last known spools stay
        return self.spools


def _spool(s: dict) -> dict:
    """One spool as the page needs it. filled: how full to draw it, in steps of 10%, None if nobody weighed it."""
    f = s.get("filament") or {}
    left = s.get("remaining_weight")
    full = s.get("initial_weight") or f.get("weight") or 1000          # what was on it when it was new
    several = [c.strip().lstrip("#")[:6] for c in str(f.get("multi_color_hexes") or "").split(",") if c.strip()]      # a rainbow spool
    return {"id": s["id"], "name": f.get("name") or "", "vendor": (f.get("vendor") or {}).get("name") or "",
            "material": f.get("material") or "", "color": (f.get("color_hex") or (several or [""])[0]).lstrip("#")[:6], "colors": several,
            "left_g": None if left is None else round(left), "place": str(s.get("location") or "").strip(),
            "filled": None if left is None else min(100, max(0, int(left / full * 10 + 0.5) * 10))}      # 140 of 1000 g is 10, 160 is 20


async def look_around() -> dict:
    """Pi Slicer and Spoolman on this same machine, at their usual ports. Used once, on the first start."""
    found = {}
    async with httpx.AsyncClient(timeout=3, trust_env=False) as c:
        for key, url, path, field in (("pislicer_url", "http://localhost:8090", "/api/health", "ok"),
                                      ("spoolman_url", "http://localhost:7912", "/api/v1/info", "version")):
            try:
                if (await c.get(url + path)).json().get(field):
                    found[key] = url
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
    return found
