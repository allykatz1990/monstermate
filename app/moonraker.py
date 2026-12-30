"""
moonraker.py: talk to one printer, gently.

One request asks for everything we need at once, over a single kept-open
connection. No websocket is used on purpose: Rinkhals (Kobra S1) allows only
five websockets in total, and Mainsail, Home Assistant and FDM Monster already
use some of them.
"""
import httpx

# print_stats and virtual_sdcard have to be asked for TOGETHER: Rinkhals copies
# the layer number from virtual_sdcard into print_stats.info only then
# (kobra.py, patch_status).
OBJECTS = "webhooks&print_stats&virtual_sdcard"
BUSY = ("printing", "paused")


class Printer:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.id = cfg["id"]
        headers = {"X-Api-Key": cfg["api_key"]} if cfg["api_key"] else {}
        self.http = httpx.AsyncClient(
            base_url=cfg["url"], headers=headers, timeout=8,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1, keepalive_expiry=120),
            trust_env=False)          # the printer is on the home network: never through a proxy

    async def close(self):
        await self.http.aclose()

    async def status(self) -> dict:
        """
        The printer's state in plain fields. Never raises: a printer that
        doesn't answer comes back as {"online": False}.
        """
        try:
            r = await self.http.get(f"/printer/objects/query?{OBJECTS}")
            r.raise_for_status()
            return parse(r.json()["result"]["status"])
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return {"online": False, "state": "offline"}


def parse(s: dict) -> dict:
    """Moonraker's answer -> the few fields the app uses."""
    ps = s.get("print_stats") or {}
    sd = s.get("virtual_sdcard") or {}
    info = ps.get("info") or {}
    # Klipper printers fill print_stats.info only if the slicer writes
    # SET_PRINT_STATS_INFO lines; None then, and the time lapse falls back to a timer.
    layer = info.get("current_layer")
    total = info.get("total_layer")
    if layer is None:
        layer, total = sd.get("current_layer"), sd.get("total_layer")
    return {
        "online": True,
        "ready": (s.get("webhooks") or {}).get("state") == "ready",
        "state": str(ps.get("state") or "standby").lower(),
        "file": ps.get("filename") or "",
        "seconds": float(ps.get("print_duration") or 0),
        "progress": float(sd.get("progress") or 0),
        "layer": int(layer) if layer is not None else None,
        "layers": int(total) if total else None,
        "message": ps.get("message") or "",
    }
