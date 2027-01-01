"""
fake_lan.py: a pretend Kobra S1's LAN Mode, for the tests: the handshake on port
18910 and just enough of an MQTT broker to answer app/lan.py. Told to print, it
downloads the file like the real one, checks it, and starts the pretend Moonraker.

Run:  python tests/fake_lan.py http://127.0.0.1:7125
"""
import asyncio
import base64
import hashlib
import json
import os
import sys

import httpx
import uvicorn
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi import FastAPI, Request

PRINTER, BROKER = sys.argv[1], 18911
TOKEN, IV = "0123456789abcdef" * 2, "fedcba9876543210"
app = FastAPI()
S = {"mode": "lan", "start_code": 200, "silent": False, "dry_code": 200, "stuck": False}
DRYER = {"status": 0, "target_temp": 0, "duration": 0, "remain_time": 0}
GOT: list = []              # every command, so a test can see exactly what was sent
FETCHED: list = []          # (size right?, checksum right?) for each download
SLOTS = [{"index": 0, "type": "PETG", "color": [0, 53, 148], "edit_status": 1}, {"index": 1, "type": "ASA", "color": [1, 1, 1], "status": 5, "edit_status": 1},
         {"index": 2, "type": "", "color": [0, 0, 0], "edit_status": 2}, {"index": 3, "type": "PLA", "color": [16, 23, 179], "edit_status": 1}]


@app.get("/info")
def info():
    return {"token": TOKEN, "ctrlInfoUrl": "http://127.0.0.1:18910/ctrl", "modelId": "20025", "ctrlType": S["mode"]}


@app.post("/ctrl")
def ctrl(ts: str, nonce: str, sign: str, did: str):
    keyed = hashlib.md5(TOKEN[:16].encode()).hexdigest()
    if sign != hashlib.md5(f"{keyed}{ts}{nonce}".encode()).hexdigest():
        return {"code": 401, "message": "bad sign"}
    pad = padding.PKCS7(128).padder()
    raw = pad.update(json.dumps({"broker": f"mqtt://127.0.0.1:{BROKER}", "username": "u", "password": "p", "deviceId": "dev"}).encode()) + pad.finalize()
    enc = Cipher(algorithms.AES(TOKEN[16:32].encode()), modes.CBC(IV.encode())).encryptor()
    return {"code": 200, "data": {"info": base64.b64encode(enc.update(raw) + enc.finalize()).decode(), "token": IV}}


async def answer(msg: dict) -> dict | None:
    GOT.append(msg)
    out = {"type": msg["type"], "action": msg["action"], "msgid": msg["msgid"], "code": 200, "state": "done"}
    if msg["action"] == "getInfo":
        out["data"] = {"multi_color_box": [{"id": 0, "model_id": 40002, "temp": 30, "loaded_slot": 1, "drying_status": DRYER, "slots": SLOTS}]}
    if msg["action"] == "setDry":
        if S["dry_code"] != 200:
            return {**out, "code": S["dry_code"], "state": "failed"}
        want = msg["data"]["multi_color_box"][0]["drying_status"]
        if not S["stuck"]:             # stuck: says yes and changes nothing
            DRYER.update(want, remain_time=want["duration"])
            unit = {"dryer_status": "drying" if want["status"] else "stop", "dryer_target_temp": want["target_temp"], "dryer_remaining": want["duration"]}
            async with httpx.AsyncClient(trust_env=False) as c:
                await c.post(f"{PRINTER}/fake/set", json={"mmu_machine": {"unit_0": unit}})
    if msg["action"] == "start":
        if S["silent"]:
            return None
        if S["start_code"] != 200:
            return {**out, "code": S["start_code"], "state": "failed", "msg": "no"}
        d = msg["data"]
        async with httpx.AsyncClient(trust_env=False) as c:
            body = (await c.get(d["url"])).content
            FETCHED.append([len(body) == d["filesize"], hashlib.md5(body).hexdigest() == d["md5"]])
            await c.post(f"{PRINTER}/printer/print/start", params={"filename": d["filename"]})
    return out


def packet(kind: int, body: bytes) -> bytes:
    n, size = len(body), b""
    while True:
        n, digit = divmod(n, 128)
        size += bytes([digit | (128 if n else 0)])
        if not n:
            return bytes([kind]) + size + body


async def broker(r: asyncio.StreamReader, w: asyncio.StreamWriter):
    """MQTT 3.1.1, only what paho sends: connect, subscribe, publish, ping, disconnect."""
    try:
        while True:
            kind = (await r.readexactly(1))[0]
            n = shift = 0
            while True:
                b = (await r.readexactly(1))[0]
                n |= (b & 127) << shift
                shift += 7
                if b < 128:
                    break
            body = await r.readexactly(n)
            if kind >> 4 == 1:
                w.write(packet(0x20, b"\0\0"))
            elif kind >> 4 == 8:
                w.write(packet(0x90, body[:2] + b"\0"))
            elif kind >> 4 == 12:
                w.write(packet(0xD0, b""))
            elif kind >> 4 == 14:
                break
            elif kind >> 4 == 3:
                t = 2 + int.from_bytes(body[:2])
                w.write(packet(0x40, body[t:t + 2]))
                topic = b"anycubic/report"
                if DRYER["status"]:        # a drying ACE sends its own news in between, without being asked
                    news = {"type": "multiColorBox", "action": "autoUpdateDryStatus", "code": 200, "state": "done", "data": {"multi_color_box": [{"id": 0}]}}
                    w.write(packet(0x30, len(topic).to_bytes(2) + topic + json.dumps(news).encode()))
                reply = await answer(json.loads(body[t + 2:]))
                if reply:
                    w.write(packet(0x30, len(topic).to_bytes(2) + topic + json.dumps(reply).encode()))
            await w.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        w.close()


@app.post("/fake/set")
async def fake_set(request: Request):
    S.update(await request.json())
    return S


@app.get("/fake/got")
def fake_got():
    return {"got": GOT, "fetched": FETCHED}


async def main():
    await asyncio.start_server(broker, "127.0.0.1", BROKER)
    await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18910, log_level="warning")).serve()

os.environ.pop("HTTP_PROXY", None)
asyncio.run(main())
