"""
lan.py: start a print and dry filament over an Anycubic Kobra's own LAN Mode.

This is Pi Slicer's app/ace.py (github.com/allykatz1990/pislicer, 0.3.1, MIT, by the
same author) with one change: it's a class that is told which printer to talk to,
where Pi Slicer only knows one. Files from Pi Slicer still go through Pi Slicer
(sender.py); this copy is for files Pi Slicer has never seen, the ones in projects.
If the message format has to be corrected, correct it in both places.

How it works
------------
An Anycubic Kobra S1 (and its Kobra 3 / X relatives) in LAN Mode runs its own MQTT
broker on the network. Its login comes from a two-step handshake on port 18910.
Once connected, the printer answers questions and takes commands. No cloud, no
SSH, and no change to the printer's settings. The protocol follows the
independent, MIT-licensed write-up in github.com/Nino6689/anycubic-lan
(docs/PROTOCOL.md), tested by its author on a Kobra S1 with an ACE Pro:
  - the handshake (sections 2-3),
  - "multiColorBox" / "getInfo"   -> each ACE unit, its slots and dryer
  - "multiColorBox" / "setDry"    -> start (status 1) or stop (status 0) drying
  - "print" / "start"             -> print a file from an ACE slot (section 7.3)

The ACE Pro (model id 40001) dries at 55 C at most and silently refuses more
(code 11505), so temperatures are held to the unit's limit before sending.

These calls wait for the printer, so run them with asyncio.to_thread.
"""
from __future__ import annotations

import base64
import hashlib
import json
import random
import ssl
import string
import threading
import time
import uuid
from urllib.parse import urlparse

import httpx

TOPIC = "anycubic/anycubicCloud/v1"
# Highest drying temperature each ACE model accepts, by its model_id.
MAX_TEMP = {40001: 55,          # ACE Pro: refuses more (code 11505)
            40002: 65}          # reported on a Kobra S1; the ACE Pro 2 dries up to 65 C
DEFAULT_MAX_TEMP = 65           # other / newer units: the printer has the last word
MIN_TEMP, MIN_MINUTES, MAX_MINUTES = 35, 30, 24 * 60

# Starting points by material, editable on the page before you press Start.
# Each is capped at the unit's own limit when sent.
PRESETS = {"PLA": (45, 240), "PETG": (65, 240), "TPU": (50, 240), "ABS": (65, 240),
           "ASA": (65, 240), "PA": (65, 480), "PC": (65, 360)}


class LanError(ValueError):
    """The printer said no, or LAN Mode can't be used. Nothing was started."""


class NoAnswer(LanError):
    """The message was sent and no answer came. It may have worked."""


# ---------------------------------------------------------------------------
# Handshake (PROTOCOL.md sections 2 and 3)
# ---------------------------------------------------------------------------

def _rand(chars: str, n: int) -> str:
    return "".join(random.SystemRandom().choice(chars) for _ in range(n))


def handshake(host: str) -> dict:
    """Ask the printer for its broker address and credentials."""
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    try:
        r = httpx.get(f"http://{host}:18910/info", timeout=10, trust_env=False)
        doc = json.loads(r.text)                 # served without a JSON content type
    except (httpx.HTTPError, ValueError):
        raise LanError("The printer didn't answer on its LAN Mode port. Is it on, and is "
                       "LAN Mode switched on in the printer's network settings?")
    if not isinstance(doc, dict) or not all(k in doc for k in ("token", "ctrlInfoUrl", "modelId")):
        raise LanError("This printer doesn't support LAN Mode control.")
    if doc.get("ctrlType") != "lan":
        raise LanError("LAN Mode is off on the printer, so it can't be told which ACE slot to use.")

    token = str(doc["token"])
    sign_key, aes_key = token[:16], token[16:32]
    ts = int(time.time() * 1000)
    nonce = _rand(string.ascii_letters + string.digits, 6)
    keyed = hashlib.md5(sign_key.encode()).hexdigest()
    sign = hashlib.md5(f"{keyed}{ts}{nonce}".encode()).hexdigest()
    did = _rand(string.ascii_uppercase + string.digits, 32)
    try:
        r = httpx.post(f"{doc['ctrlInfoUrl']}?ts={ts}&nonce={nonce}&sign={sign}&did={did}",
                       timeout=10, trust_env=False)
        body = r.json()
    except (httpx.HTTPError, ValueError):
        raise LanError("The printer refused the LAN Mode handshake.")
    data = body.get("data") or {}
    if body.get("code") != 200 or not data.get("info") or not data.get("token"):
        raise LanError(f"The printer refused the LAN Mode handshake ({body.get('message') or body.get('code')}).")

    iv = str(data["token"]).encode()[:16].ljust(16, b"\0")
    dec = Cipher(algorithms.AES(aes_key.encode()), modes.CBC(iv)).decryptor()
    raw = dec.update(base64.b64decode(data["info"])) + dec.finalize()
    unpad = padding.PKCS7(128).unpadder()
    try:
        info = json.loads((unpad.update(raw) + unpad.finalize()).decode())
    except ValueError:
        raise LanError("The printer's LAN Mode answer couldn't be read.")
    broker = urlparse(info["broker"])
    return {"host": broker.hostname, "port": broker.port or 9883, "tls": broker.scheme == "mqtts",
            "username": info["username"], "password": info["password"],
            "device_id": info["deviceId"], "model_id": str(doc["modelId"])}


# ---------------------------------------------------------------------------
# One request, one reply
# ---------------------------------------------------------------------------

def _exchange(creds: dict, kind: str, action: str, data, timeout: float = 10.0) -> dict:
    """Publish one message and wait for the printer's reply of the same kind."""
    import paho.mqtt.client as mqtt

    base = f"{TOPIC}/printer/public/{creds['model_id']}/{creds['device_id']}"
    msgid = str(uuid.uuid4())
    got, done = {}, threading.Event()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id="monstermate-" + uuid.uuid4().hex[:12])
    client.username_pw_set(creds["username"], creds["password"])
    if creds["tls"]:
        # The printer's certificate is self-signed for its own address: there is
        # nothing to verify against. The link is still encrypted, on your LAN.
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)

    def on_connect(c, _u, _f, rc, _p):
        if rc != 0:
            got["error"] = f"connect refused ({rc})"
            done.set()
            return
        c.subscribe(f"{base}/#")
        if got.get("sent"):
            return                       # a reconnect: never send a print start twice
        got["sent"] = True
        c.publish(f"{TOPIC}/web/printer/{creds['model_id']}/{creds['device_id']}/{kind}",
                  json.dumps({"type": kind, "action": action, "timestamp": int(time.time() * 1000),
                              "msgid": msgid, "data": data}), qos=1)

    def on_message(_c, _u, msg):
        try:
            payload = json.loads(msg.payload)
        except ValueError:
            return
        # The reply is a report of the same kind. It usually echoes our msgid,
        # but the protocol notes don't promise that for every action, so any
        # report of this kind counts (the page re-reads the state afterwards).
        # Except the news an ACE sends by itself while it dries: it answers nobody.
        if payload.get("type") == kind and not str(payload.get("action") or "").startswith("autoUpdate"):
            if payload.get("msgid") == msgid or "reply" not in got:
                got["reply"] = payload
            if payload.get("msgid") in (msgid, None) or payload.get("action") == action:
                done.set()

    client.on_connect, client.on_message = on_connect, on_message
    try:
        client.connect(creds["host"], creds["port"], keepalive=30)
    except OSError as e:
        raise LanError(f"Couldn't connect to the printer's LAN Mode broker ({e.__class__.__name__}).")
    client.loop_start()
    try:
        done.wait(timeout)
        if "reply" in got and not done.is_set():
            pass                         # a report of this kind came, just not ours: use it
    finally:
        client.loop_stop()
        client.disconnect()
    if "error" in got:
        raise ConnectionError(got["error"])
    if "reply" not in got:
        raise NoAnswer("The printer didn't answer.")
    return got["reply"]


def _max_temp(model_id) -> int:
    try:
        return MAX_TEMP.get(int(model_id), DEFAULT_MAX_TEMP)
    except (TypeError, ValueError):
        return DEFAULT_MAX_TEMP


def _check(reply: dict) -> None:
    code = reply.get("code")
    if code not in (None, 200) or reply.get("state") == "failed":
        hint = " The temperature may be above what this ACE allows." if code == 11505 else ""
        msg = f"{reply.get('msg')}, " if reply.get("msg") and reply.get("msg") != "done" else ""
        raise LanError(f"The printer refused it ({msg}code {code}).{hint}")


def _rgb(hex6: str) -> list:
    h = (hex6 or "808080").lstrip("#")[:6].ljust(6, "0")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


class Lan:
    """One printer's LAN Mode."""

    def __init__(self, host: str):
        self.host = host
        self._creds = None
        self._lock = threading.Lock()

    def _request(self, kind: str, action: str, data, timeout: float = 10) -> dict:
        """With the login from last time; one fresh handshake if it stopped working."""
        with self._lock:
            for attempt in (1, 2):
                if self._creds is None:
                    self._creds = handshake(self.host)
                try:
                    return _exchange(self._creds, kind, action, data, timeout)
                except ConnectionError:
                    self._creds = None           # it changes when the printer restarts
                    if attempt == 2:
                        raise LanError("The printer's LAN Mode broker refused the login.")

    def status(self) -> dict:
        """Every ACE unit: temperature, dryer state and its temperature limit."""
        reply = self._request("multiColorBox", "getInfo", {})
        boxes = []
        for b in (reply.get("data") or {}).get("multi_color_box") or []:
            d = b.get("drying_status") or {}
            boxes.append({
                "id": b.get("id", 0), "model_id": b.get("model_id"), "temp": b.get("temp"),
                "max_temp": _max_temp(b.get("model_id")),
                "drying": bool(d.get("status")), "target_temp": d.get("target_temp"),
                "duration": d.get("duration"), "remain_time": d.get("remain_time"),
                "materials": sorted({s.get("type") for s in b.get("slots") or [] if s.get("type")}),
                # Each slot: 0-based index, material, colour, and whether a spool is in it
                # (edit_status 2 = empty slot, per the protocol notes).
                "slots": [{"index": s.get("index", i), "type": s.get("type") or "",
                           "color": "".join(f"{int(c):02X}" for c in (s.get("color") or [128, 128, 128])[:3]),
                           "empty": s.get("edit_status") == 2,
                           "loaded": s.get("status") == 5 or b.get("loaded_slot") == s.get("index", i)}
                          for i, s in enumerate(b.get("slots") or [])],
            })
        return {"boxes": boxes, "presets": PRESETS}

    def start_drying(self, box: int, temp: int, minutes: int, model_id=None) -> dict:
        temp = max(MIN_TEMP, min(int(temp), _max_temp(model_id)))
        minutes = max(MIN_MINUTES, min(int(minutes), MAX_MINUTES))
        reply = self._request("multiColorBox", "setDry", {"multi_color_box": [{
            "id": int(box),
            "drying_status": {"status": 1, "target_temp": temp, "duration": minutes, "remain_time": None}}]})
        _check(reply)
        return {"box": int(box), "temp": temp, "minutes": minutes}

    def stop_drying(self, box: int) -> None:
        # The same message with status 0. The printer wants the other fields too; these are
        # the values the Home Assistant integration hass-anycubic_cloud sends for a stop.
        _check(self._request("multiColorBox", "setDry", {"multi_color_box": [{
            "id": int(box), "drying_status": {"status": 0, "target_temp": 40, "duration": 0, "remain_time": None}}]}))

    def start_print(self, url: str, md5: str, size: int, filename: str, slot: dict, paint_color: str,
                    level: bool, flow: bool = False, paint_index: int = 0) -> dict:
        """
        Start a print through LAN Mode, feeding it from one ACE slot. The printer
        downloads the file from `url` itself (plain HTTP on your network), then
        prints it, leveling first if `level`. This is the message the protocol
        notes confirm on a Kobra S1 (section 7.3, "Printing a file the printer
        does not have yet"); the printer refuses a start with no ams_settings.
        slot: {"index": 0-based slot, "type": material, "color": "RRGGBB"}.
        paint_index: which filament of the file's list the print uses, 0 for the first.
        """
        task = {"ai_detect": 0, "camera_timelapse": 0}
        if level:
            task["auto_leveling"] = 1                  # confirmed on a Kobra S1 (protocol notes 7.3)
        if flow:
            # The printer's own flow calibration before the print. The same
            # task_settings key Rinkhals sends for this (kobra.py, mqtt_print_file)
            # and one the protocol notes list from Anycubic's slicer; not yet
            # confirmed on a printer over LAN Mode. If the printer refuses it,
            # _check() reports that and the print doesn't start.
            task["flow_calibration"] = 1
        data = {"taskid": "-1", "url": url, "md5": md5, "filesize": int(size), "filename": filename,
                "filepath": "/", "filetype": 0, "project_type": 1, "file_key": "", "file_name": "",
                "task_settings": task,
                "ams_settings": {"use_ams": True, "ams_box_mapping": [{
                    "paint_index": int(paint_index), "ams_index": int(slot["index"]),
                    "paint_color": _rgb(paint_color or slot.get("color")), "ams_color": _rgb(slot.get("color")),
                    "material_type": slot.get("type") or "PLA"}]}}
        reply = self._request("print", "start", data, 45)
        _check(reply)
        return {"state": reply.get("state"), "slot": int(slot["index"]), "level": level, "flow": flow}
