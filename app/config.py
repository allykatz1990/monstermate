"""
config.py: every setting, in one place.

There are two kinds:
  - Environment variables (.env, written by install.sh) for things that need a
    restart, such as the port. See .env.example.
  - DATA_DIR/config.json for things you change on the Settings page: the list of
    printers with their cameras, and the optional add-ons.

config.json is created on the first start from PRINTER_URL, CAMERA_STREAM_URL and
the other *_URL variables, so install.sh can ask a few questions and be done.
After that the file wins and those variables are ignored. BEFORE_START_URL is the one
exception: a config.json from before 0.4.0 has no such setting, so there it still counts
until the Settings page is saved.
"""
import json
import os
import pathlib
import re
import threading
from urllib.parse import urlparse

# Where config.json and the time lapses live. Docker mounts ./data here.
DATA_DIR = pathlib.Path(os.getenv("DATA_DIR", "/data"))
TIMELAPSE_DIR = DATA_DIR / "timelapses"
CONFIG_FILE = DATA_DIR / "config.json"


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


# --- How often the printer is asked for its state (seconds) -------------------
# The Kobra S1's small CPU is busy while printing, and heavy polling has been
# linked to its ACE dropping out. So: ONE small request at a time, over one
# kept-open connection, and never the printer's own webcam.
POLL_PRINTING = _num("POLL_PRINTING", 5)     # also how closely stills follow a layer change
POLL_IDLE = _num("POLL_IDLE", 15)
POLL_OFFLINE = _num("POLL_OFFLINE", 30)      # printer switched off or not answering
POLL_ACE = _num("POLL_ACE", 30)              # the filament changer, added to one of the requests above

# --- Time lapse ----------------------------------------------------------------
# Longest wait between stills on one layer. A very slow layer (or a layer number
# that stops updating) still gets a still this often.
MAX_GAP = _num("TIMELAPSE_MAX_GAP", 600)
# Printers that never report layers: wait NO_LAYER_WAIT for heating and leveling
# to be over, then take one still every NO_LAYER_INTERVAL.
NO_LAYER_WAIT = _num("TIMELAPSE_NO_LAYER_WAIT", 600)
NO_LAYER_INTERVAL = _num("TIMELAPSE_NO_LAYER_INTERVAL", 60)
VIDEO_FPS = _num("TIMELAPSE_FPS", 25)
VIDEO_HEIGHT = int(_num("TIMELAPSE_HEIGHT", 1080))
# Stop taking stills when the disk has less than this left, so a long print can
# never fill the Pi.
MIN_FREE_GB = _num("TIMELAPSE_MIN_FREE_GB", 5)

# --- Before a print starts ----------------------------------------------------------
# Seconds between telling BEFORE_START_URL that a print is coming and starting it.
# An off-grid charger needs about 7 s to turn down, and up to twice that when it's
# still busy with an earlier command (sender.py, _warn_house).
BEFORE_START_WAIT = min(60, max(0, _num("BEFORE_START_WAIT", 15)))

_lock = threading.Lock()
_cache: dict | None = None


def slug(text: str, limit: int = 40) -> str:
    """Letters, digits, dash and underscore only: safe as a folder or file name."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text or "").strip("-")[:limit] or "unnamed"


def clean_url(value) -> str:
    """'' or an http(s) address without a trailing slash. Raises ValueError if it's neither."""
    value = str(value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    u = urlparse(value)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"Not a web address: {value}")
    return value.rstrip("/")


def _first_config() -> dict:
    """The starting config.json, from the answers install.sh put in the environment."""
    printers = []
    if os.getenv("PRINTER_URL"):
        printers.append({
            "name": os.getenv("PRINTER_NAME", "Printer"),
            "url": os.getenv("PRINTER_URL"),
            "stream_url": os.getenv("CAMERA_STREAM_URL", ""),
            "snapshot_url": os.getenv("CAMERA_SNAPSHOT_URL", ""),
            "timelapse": True,
        })
    return {"printers": printers,
            "spoolman_url": os.getenv("SPOOLMAN_URL", ""),
            "pislicer_url": os.getenv("PISLICER_URL", ""),
            "before_start_url": os.getenv("BEFORE_START_URL", "")}


def validate(raw: dict) -> dict:
    """Tidy a config: known fields only, checked addresses, a unique id per printer."""
    out = {"printers": []}
    used = set()
    for p in raw.get("printers") or []:
        name = str(p.get("name") or "Printer").strip()[:60]
        pid = slug(str(p.get("id") or name).lower())
        while pid in used:                       # two printers with one name: kobra-s1, kobra-s1-2
            m = re.search(r"-(\d+)$", pid)
            pid = f"{pid[:m.start()]}-{int(m[1]) + 1}" if m else f"{pid}-2"
        used.add(pid)
        url = clean_url(p.get("url"))
        if not url:
            raise ValueError(f"{name} needs a printer address")
        out["printers"].append({
            "id": pid, "name": name, "url": url,
            "api_key": str(p.get("api_key") or "").strip(),   # Moonraker API key; most printers need none
            "stream_url": clean_url(p.get("stream_url")),
            "snapshot_url": clean_url(p.get("snapshot_url")),
            "timelapse": bool(p.get("timelapse", True)),
            # Part of the slicer's printer name, like "Kobra S1". Only files sliced
            # for a printer with this in its name can be sent here (sender.py).
            "accepts": str(p.get("accepts") or "").strip()[:60],
        })
    for k in ("spoolman_url", "pislicer_url", "before_start_url"):
        out[k] = clean_url(raw.get(k))
    out["pislicer_password"] = str(raw.get("pislicer_password") or "")
    out["looked_around"] = bool(raw.get("looked_around"))      # add-ons were searched for once (addons.py)
    return out


def _write(cfg: dict) -> None:
    """Write to a temporary file and swap it in, so a power cut can't leave half a file."""
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    tmp.chmod(0o600)                             # it can hold API keys and a password
    tmp.replace(CONFIG_FILE)


def load() -> dict:
    """The current config. Read from disk once, then kept in memory until saved."""
    global _cache
    with _lock:
        if _cache is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            TIMELAPSE_DIR.mkdir(parents=True, exist_ok=True)
            if CONFIG_FILE.exists():
                _cache = validate({"before_start_url": os.getenv("BEFORE_START_URL", ""), **json.loads(CONFIG_FILE.read_text())})
            else:
                _cache = validate(_first_config())
                _write(_cache)
        return _cache


def save(raw: dict) -> dict:
    global _cache
    cfg = validate(raw)
    with _lock:
        _write(cfg)
        _cache = cfg
    return cfg
