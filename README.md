# MonsterMate

A small companion for [FDM Monster](https://github.com/fdm-monster/fdm-monster) and other Moonraker setups, made for a Raspberry Pi and an Anycubic Kobra S1 running [Rinkhals](https://github.com/rinkhals-community/Rinkhals). It works with any Moonraker (Klipper) printer.

- **Time lapse of every print:** one still per layer, and a video when the print ends. Cancelled and failed prints get one too, and the stills are always kept.
- **One camera, many viewers:** an ESP32 camera can only feed one viewer at a time. MonsterMate connects to it once and passes the picture on to everyone, FDM Monster included.
- **What's in the ACE:** each slot's material and color, the Spoolman spool in it and the grams left (tagged with [SpoolTag](https://github.com/allykatz1990/spooltag) or any app that sets the slot's spool). A warning shows when the ACE drops out, with the time and the layer.
- **Send files from [Pi Slicer](https://github.com/allykatz1990/pislicer) to a free printer:** pick the ACE slot, and level the bed, run flow calibration or dry the filament with it. It never sends to a busy printer, and nothing starts by itself.
- **Projects:** upload sliced files from your computer, as a zip, a folder or one by one. Folders become stages, each file shows its picture, time and grams, and a file is checked off when its print finishes. You always see how many files, hours and grams are left.
- **Several printers:** any mix of Moonraker printers. The ACE parts only show for a printer that has one.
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

## Projects

On the **Projects** tab, choose **Add a zip** (or a folder, or files):

```
Boat.zip
  batch one/hull_plate.gcode        ->  project "Boat", stage "batch one"
  batch two/hull_plate.gcode        ->  stage "batch two": the same name is fine, it's another file
```

- One folder around everything is taken as the project, not as a stage.
- Stages are sorted like people do it: batch 0, one, two, three, 3.5, four. **Move up** and **Move down** change that.
- Adding the same zip or folder again only brings in what's new. A file that was sliced again replaces the old one and is open again.
- **Names:** a slicer names a plate after its first part, which hides the rest. **Rename** takes any name, or makes one from the parts on the plate, like `Plate 11: hull_3, lid_1`. **Name plates by their parts**, at the bottom of a project, does all of them at once and leaves the ones you named yourself. The file and the name of a plate the printer already got don't change.
- **Checking off:** by hand, or by itself when the printer was seen printing that file and then reports it complete. A cancelled or failed print stays open. This works for prints started here, or with **Send only** and then on the printer's own screen.
- Only G-code is taken from a zip. A zip with paths that point outside it is refused, and nothing is unpacked unless 5 GB of disk stays free (`TIMELAPSE_MIN_FREE_GB`).
- The files are in `data/projects`. Deleting a project on the page deletes them there, never on your computer.

A project file goes to a Kobra with an ACE the same way Pi Slicer sends one: over the printer's LAN Mode, which has to be on. The printer then downloads the file from MonsterMate. The file has to use one filament; for more, use **Send only** and pick the slots on the printer's screen.

## Sending a file from Pi Slicer

The **Pi Slicer** tab lists what Pi Slicer has sliced. **Send to a printer** asks the printer for its state, then shows what that printer can do.

- **The printer Pi Slicer is set up for** gets the full screen: ACE slot, leveling, flow calibration and drying. MonsterMate asks Pi Slicer to do these.
- **Any other printer** gets a plain upload and start. Fill in *Takes files sliced for* in its settings with a part of the slicer's printer name (like `MX Pro`). Files sliced for another printer are refused.
- **Drying** shares one warm box between all slots, so the limit is the lowest of Pi Slicer's presets for the filaments that are loaded. With PLA in one slot, that's 45°C.
- Your last choices are remembered for each printer.
- Only the first ACE's four slots can be picked, because that's what Pi Slicer's start command supports.

Leveling and drying have been used on a real Kobra S1 through Pi Slicer. Flow calibration hasn't been confirmed there yet.

Pi Slicer (port 8090) and Spoolman (port 7912) on the same machine are found on the first start. Otherwise, set their addresses on the **Settings** page.

## Off-grid: make room for the bed heater

A Kobra S1 draws about 1,200 W while the bed heats. On a generator that is also charging batteries, that can be too much at once. MonsterMate can tell Home Assistant that a print is coming, wait 15 seconds, and only then start it:

1. In Home Assistant, make an automation with a **Webhook** trigger (POST, local network only) that turns your charger down for a while.
2. Put the webhook's address in **Settings > Tell this address before a print starts**.

- It works for every print started from MonsterMate, with leveling on or off. A pause in the G-code doesn't help with leveling on: the printer heats the bed on the start command, before it reads the file.
- The address is called twice, before and after the wait, so a hold of 30 seconds also covers the time the printer needs to fetch the file.
- If it doesn't answer within 4 seconds, the print starts anyway and the page says so. Home Assistant also answers "fine" to a webhook it doesn't know, so check once that your automation really runs.
- Prints started on the printer's screen, or from another program, don't go through MonsterMate and aren't covered.
- The wait is `BEFORE_START_WAIT` in `.env`.

## Security

There is no login. Keep it on your home network or a private VPN such as Tailscale, and don't open it to the internet. API keys and the Pi Slicer password are stored in `data/config.json`, readable only by your user, and never sent back to the page.

## How it's put together

Python (FastAPI) and one plain web page, no build step.

| File | What it does |
|---|---|
| `app/watcher.py` | one loop per printer: ask for its state, tell the time lapse, sleep |
| `app/moonraker.py` | the single request to the printer, and what its answer means |
| `app/timelapse.py` | when to take a still, resuming after a restart, making the video |
| `app/camera.py` | the camera relay and single stills |
| `app/addons.py` | Pi Slicer and Spoolman |
| `app/projects.py` | projects, stages, uploads, zips, and checking files off |
| `app/gcode.py` | what a sliced file says about itself: time, grams, printer, picture |
| `app/lan.py` | starting a project file over a Kobra's LAN Mode (a copy of Pi Slicer's `ace.py`) |
| `app/sender.py` | the send screen's options, its checks, and sending |
| `app/config.py` | every setting |
| `app/main.py` | the web server and its API |
| `app/static/` | the page |

### Tests

They run the real app and real ffmpeg against a pretend printer (with its LAN Mode), camera, Pi Slicer and Spoolman (`tests/fake_*.py`), so no printer is needed:

```sh
pip install -r requirements.txt pytest pillow python-multipart websockets
python -m pytest tests
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Not affiliated with Anycubic, FDM Monster or Rinkhals.
