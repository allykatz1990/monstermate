# MonsterMate

A small companion for [FDM Monster](https://github.com/fdm-monster/fdm-monster) and other Moonraker setups, made for a Raspberry Pi and an Anycubic Kobra S1 running [Rinkhals](https://github.com/rinkhals-community/Rinkhals). It works with any Moonraker (Klipper) printer.

- **Time lapse of every print:** one still per layer, and a video when the print ends. Cancelled and failed prints get one too, and the stills are always kept.
- **One camera, many viewers:** an ESP32 camera can only feed one viewer at a time. MonsterMate connects to it once and passes the picture on to everyone, FDM Monster included.
- **Gentle on the printer:** one small question every few seconds, no websocket, and never the printer's own webcam. A Kobra S1's processor is easily overloaded, and that has been linked to its ACE dropping out mid-print.

It's a separate app that sits next to FDM Monster, not a fork of it, so FDM Monster can be updated freely.

## What you need

- A Raspberry Pi 4 or 5 (or any 64-bit Linux machine) with Docker
- A printer with Moonraker
- A network camera with an MJPEG stream, for example an ESP32 board with ESPHome's [camera web server](https://esphome.io/components/esp32_camera_web_server.html). A still address is optional; without one, stills come from the stream.

## Install

```sh
git clone https://github.com/allykatz1990/monstermate.git
cd monstermate
sudo ./install.sh
```

It asks for the printer and camera addresses, builds the app and prints the address to open (port 8095, or the next free one).

- **Update:** `git pull && sudo ./install.sh --yes`
- **Remove:** `sudo ./install.sh --uninstall`

More printers go on the **Settings** page.

### FDM Monster itself

If you don't have it yet, `fdm-monster/docker-compose.yml` runs it in one container:

```sh
mkdir -p ~/fdm-monster && cp fdm-monster/docker-compose.yml ~/fdm-monster/
cd ~/fdm-monster && sudo docker compose up -d
```

Open port 4000, make your login, and tick **Settings > Experimental > Enable Experimental Moonraker Support** before you add the printer.

FDM Monster 2.1.2 can show a Moonraker printer going online and offline when it's fine: it replaces the printer's state with a partial update. `fdm-monster/fix-offline-flapping.sh` corrects that one file and mounts the fixed copy. It checks first, and changes nothing if the file is different from the one it knows.

### Show the camera in FDM Monster

Settings shows a **Camera address for FDM Monster** under each printer. In FDM Monster, open **Cameras**, edit or add the camera, and use that address.

## Time lapses

They are in the `data/timelapses` folder, one folder per print:

```
data/timelapses/kobra-s1/2026-12-29_1832_test-box/
  frames/f000001_L0001.jpg ...     every still, with its layer number
  meta.json                        what was printed and how it ended
  2026-12-29_1832_test-box_complete.mp4
```

- The video is made after the print, one at a time and at the lowest priority.
- If the Pi restarts during a print, the time lapse goes on in the same folder.
- If a still fails, that layer is skipped and counted as missed.
- A layer that takes longer than 10 minutes gets extra stills. Printers that don't report layers get one still a minute.
- It stops taking stills when less than 5 GB of disk is free.

The print head isn't parked for the still, so it shows up in a different place each time. MonsterMate only looks at the printer; it never changes your G-code.

The waits, video size and speed can be changed in `.env`. See `.env.example`.

## Security

There is no login. Keep it on your home network or a private VPN such as Tailscale, and don't open it to the internet. API keys are stored in `data/config.json`, readable only by your user, and are never sent back to the page.

## How it's put together

Python (FastAPI) and one plain web page, no build step.

| File | What it does |
|---|---|
| `app/watcher.py` | one loop per printer: ask for its state, tell the time lapse, sleep |
| `app/moonraker.py` | the single request to the printer, and what its answer means |
| `app/timelapse.py` | when to take a still, resuming after a restart, making the video |
| `app/camera.py` | the camera relay and single stills |
| `app/config.py` | every setting |
| `app/main.py` | the web server and its API |
| `app/static/` | the page |

### Tests

They run the real app and real ffmpeg against a pretend printer and a pretend camera (`tests/fake_*.py`), so no printer is needed:

```sh
pip install -r requirements.txt pytest pillow python-multipart websockets
python -m pytest tests
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Not affiliated with Anycubic, FDM Monster or Rinkhals.
