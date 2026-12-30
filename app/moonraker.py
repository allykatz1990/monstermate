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
# The filament changer: Happy Hare's names, which Rinkhals uses for the ACE.
# A printer without one simply leaves them out of its answer.
ACE_OBJECTS = "&mmu&mmu_machine"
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

    async def status(self, ace: bool = False) -> dict:
        """
        The printer's state in plain fields. Never raises: a printer that
        doesn't answer comes back as {"online": False}. With ace=True the same
        single request also brings the filament changer, under "ace".
        """
        try:
            r = await self.http.get(f"/printer/objects/query?{OBJECTS}{ACE_OBJECTS if ace else ''}")
            r.raise_for_status()
            raw = r.json()["result"]["status"]
            out = parse(raw)
            if ace:
                out["ace"] = parse_ace(raw)
            return out
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return {"online": False, "state": "offline"}

    async def upload(self, file, name: str, start: bool) -> bool:
        """Upload G-code, and start it if asked. True if Moonraker says it started."""
        r = await self.http.post("/server/files/upload", files={"file": (name, file, "application/octet-stream")},
                                 data={"root": "gcodes", "print": "true" if start else "false"}, timeout=300)
        if r.is_error:
            raise ValueError(f"The printer refused the file ({r.status_code})")
        return bool(r.json().get("print_started"))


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


def parse_ace(s: dict) -> dict | None:
    """The slots and the dryer. None if the printer has no filament changer."""
    m = s.get("mmu") or {}
    if not m.get("num_gates"):
        return None

    def at(field, i, default=None):
        values = m.get(field) or []
        return values[i] if i < len(values) and values[i] is not None else default

    gates = []
    for i in range(m["num_gates"]):
        spool = at("gate_spool_id", i, 0)
        gates.append({"slot": i + 1, "status": at("gate_status", i, -1),       # 0 empty, 1 or more filled, -1 unknown
                      "material": at("gate_material", i, "") or "", "color": str(at("gate_color", i, "") or "").lstrip("#")[:6],
                      "spool_id": spool if isinstance(spool, int) and spool > 0 else None,
                      "loaded": m.get("gate") == i})
    unit = (s.get("mmu_machine") or {}).get("unit_0") or {}
    return {"connected": bool(m.get("enabled")), "gates": gates,
            "dryer": {"on": unit.get("dryer_status") == "drying", "fault": unit.get("dryer_status") == "heater_err",
                      "temp": unit.get("dryer_temp"), "target": unit.get("dryer_target_temp"),
                      "minutes_left": unit.get("dryer_remaining"), "humidity": unit.get("dryer_humidity")} if unit else None}
