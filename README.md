# MonsterMate

A small companion for [FDM Monster](https://github.com/fdm-monster/fdm-monster) and other Moonraker setups, made for a Raspberry Pi and an Anycubic Kobra S1 running [Rinkhals](https://github.com/rinkhals-community/Rinkhals). It works with any Moonraker (Klipper) printer.

- **Time lapse of every print:** one still per layer, and a video when the print ends. Cancelled and failed prints get one too, and the stills are always kept.
- **One camera, many viewers:** an ESP32 camera can only feed one viewer at a time. MonsterMate connects to it once and passes the picture on to everyone, FDM Monster included.
- **What's in the ACE:** each slot's material and color, the Spoolman spool in it and the grams left (tagged with [SpoolTag](https://github.com/allykatz1990/spooltag) or any app that sets the slot's spool). A warning shows when the ACE drops out, with the time and the layer. Each spool's picture is filled by how much is left on it.
- **The ACE's dryer:** see what it's doing, and start, change or stop it, with or without a print.
- **Your spools in storage:** every spool in Spoolman that isn't in a printer, by its location and material, in its own color and with what's left. With a sensor in Home Assistant, the temperature and humidity of their box too.
- **Send files from [Pi Slicer](https://github.com/allykatz1990/pislicer) to a free printer:** pick the ACE slot, and level the bed, run flow calibration or dry the filament with it. It never sends to a busy printer, and nothing starts by itself.
- **Projects:** upload sliced files from your computer, as a zip, a folder or one by one. Folders become stages, each file shows its picture, time and grams, and a file is checked off when its print finishes. You always see how many files, hours and grams are left. The slicer's 3MF files and the parts' STL files are kept with them, and so are your notes and .md guides.
- **Slice a whole batch:** STL files are sorted by batch. Press one button on a batch and pick a printer. MonsterMate reads the settings from your guide, lays the parts out on as few plates as they fit, and has Pi Slicer slice them one after the other.
- **Share a project:** one zip with the STL files, the 3MF files, the list of plates and the guides you tick, and nothing sliced. Someone with another printer adds it to their MonsterMate and slices it as a batch.
- **3D view:** look at any sliced plate from all sides, and go through it layer by layer, on a phone too.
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
- If the Pi restarts during a print, or the printer loses power and you resume the print, the time lapse goes on in the same folder.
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
- G-code, 3MF, STL and .md files are taken from a zip, and everything else is left out. A zip with paths that point outside it is refused, and nothing is unpacked unless 5 GB of disk stays free (`TIMELAPSE_MIN_FREE_GB`).
- The files are in `data/projects`. Deleting a project on the page deletes them there, never on your computer.

A project file goes to a Kobra with an ACE the same way Pi Slicer sends one: over the printer's LAN Mode, which has to be on. The printer then downloads the file from MonsterMate. The file has to use one filament; for more, use **Send only** and pick the slots on the printer's screen.

### STL files, and slicing a plate again

An `.stl` in a zip or folder goes to the project's **STL files**. There you can download it, or send it to Pi Slicer.

- **Sorted by batch.** An STL in a folder belongs to that folder's batch. One without a folder belongs to the batch of the plates it is on, or to several if it's on plates of several. What is on no plate stands at the end.
- **A new zip is a batch of its own.** Add `Shore station.zip` to a project that has files already, and its loose files become the batch "Shore station", guide included. There's one exception: when most of them are there already, they are taken for a newer version and replace the old ones.
- **Each one finds its plates by its name.** The slicer writes the name of every part into the G-code, so `hull_3.stl` belongs to each plate that has a `hull_3` on it. An STL that's on no plate is kept and says so, and the page lists the parts that have no STL yet.
- **Slice** on a plate slices that plate again without leaving the page. First it lists the parts, each with its STL and how many. Then you check the settings on the same screen a batch uses, starting with the profiles of last time, and with the nozzle temperature if you had picked one. The new file takes the plate's place when it's done, with its name kept. Until then the old one stays, so a slice that fails costs nothing. It needs Pi Slicer 0.5.0 or newer. **Open these parts in Pi Slicer** is still there when you'd rather work in Pi Slicer itself.
- **Mirrored parts** have the same name in the G-code as the normal ones. So your browser compares the shape that was printed with the STL, from above and from below, and sets how many were mirrored. With two STLs of one name, it takes the one that fits the plate.
- **Where that can go wrong:** an STL that was renamed doesn't find its plate, so pick it from the list. One that was changed since, or that was scaled or laid on another side in the slicer, doesn't match the print, and the page says so. A difference that's only inside the part can't be seen. Names need *Label objects* or *Exclude objects* to be on in the slicer, as Orca-family slicers have it.

### Slicing a batch

**Slice this batch**, on each batch in **STL files**, turns all of it into sliced plates. It needs Pi Slicer 0.5.0 or newer, and works for any printer whose profile is in Pi Slicer.

1. **Pick the printer.** The bed's size, shape and no-go areas come from its profile. Parts that are too big for it are left out and say so.
2. **Pick the profiles,** a filament and a print profile for each material. Only filament profiles made of that material are offered, so ASA can't end up on a PETG profile. **Nozzle temperature** is for when you want another one than the filament profile has: it counts for these plates only, and the first layer keeps the profile's own difference. Empty leaves it to the profile, whose temperature is shown in grey. **Add a profile** takes the files your slicer exports.
3. **Check the parts.** MonsterMate reads the `.md` guides of the folder and the project: copies, mirrored ones, material, walls, infill, supports, how a part lies, and which ones not to print. Tables, lists like "`rail_post` 15, `corner_post` 2 + 2 mirrored" and sentences like "No supports. 4 walls, 25% infill" all work. A line in a table that names a folder counts for the files in that folder. If the batch was sliced before, the copies are the ones on those plates. Without a guide, every file is ticked, and the first material you pick goes for all. What the guide didn't say has a dashed edge, and you can change everything. The layer height, brims and everything else come from the print profile.
4. **Look at the plates.** Parts are packed onto as few as they fit, by their real outline, 5 mm apart. A part may be turned on the bed in quarter turns, and is never laid on another side: export an STL the way it should lie. Untick **Share plate** to give a part a plate of its own, because one failed print can take everything on its plate with it. Parts of different materials never share one, and parts the guide says to print first get the first plate.
5. **Slice.** The plates go to Pi Slicer one at a time, and the finished files come back into the project, in a folder of your choice. It goes on by itself after a restart, and a plate that fails doesn't stop the others.

Slicing only makes files. Nothing prints until you send a plate.

Printers without Moonraker, like those of Bambu Lab, work for slicing too: download the plates from the project and open them in the printer's own app. MonsterMate can't send to them or show what they're doing.

### 3MF files

A `.3mf` in a zip or folder isn't a plate, so it goes to the project's **3MF files** by itself. Download one from there, or all of them as one zip, when you want to change a plate and slice it again.

- Each one is matched to its plate, which then gets a **3MF** button. It goes by the name (`lid_1_plate(02).3mf`), by the parts on the plate (Anycubic Slicer Next, OrcaSlicer and Bambu Studio write them into the 3MF), or by the plate's number (`plate 2.3mf` in the same folder). One 3MF with several plates belongs to all of them, twins included.
- When two plates fit equally well, it isn't matched and is only listed.
- You can add them to a project that has its plates already. Nothing you have is sent or changed again.

### Guides and notes

- **When a file came in:** every file says when it was uploaded, or when it replaced an older one with the same name. Right after an upload, the page lists what was replaced, what is new and what is exactly the same as before. Files from before 0.13.0 just say uploaded.
- **Guides:** add `.md` files, and read them under **Overview**, with a menu to pick one. Headings, tables, check lists, code, GitHub's `[!WARNING]` boxes and links between the files all work. Adding a file with the same name again replaces it.
- **Notes:** every project and every stage has room for a note of your own. Markdown works there too.
- Pictures in a guide show when their address starts with `https://`. Picture files next to it aren't stored.
- Nothing in a guide can run: it is cleaned by [DOMPurify](https://github.com/cure53/DOMPurify), and the page only allows scripts that come with MonsterMate.

### Sharing a project

**Share this project**, at the bottom of a project, makes one zip for somebody else. Nothing is sent from MonsterMate: you get the file, and you decide who it goes to.

- **Goes along:** the STL files, the 3MF files and the list of plates, unless you untick them. Guides and notes only when you tick them, because most were written for yourself. The page says when one seems to have an address, a phone number or a password in it, but it can miss some, so read a guide before you tick it.
- **Never goes along:** sliced files, time lapses, what is printed, and your printers, addresses and passwords. From the copies of the 3MF files it takes the G-code, printer addresses and keys, the name of who made it, folder names of your computer and attached pictures. Your own 3MF files stay as they are.
- **Words that never go out:** write down words that must stay with you, like a street or a surprise. A file, guide or note with one of them in its name or text stays here, even when it's ticked. It can't see a word inside a picture or in the shape of a part.

To load one, press **Add a zip** in Projects and pick it as it is. The project shows the plates it came with. Since those were sliced for another printer, they aren't in there: go to **STL files**, press **Slice this batch**, and pick your own printer and profiles. The copies are filled in from the list, and so are the mirrored ones where the maker's 3MF files say so.

## 3D view

The **3D view** tab shows any plate of a project, and Pi Slicer's finished files. The **3D** button on a plate goes straight there.

- Drag to turn it, pinch or scroll to zoom, and move the slider to look inside at any layer.
- Color it by part, by line type, or in the color of the filament.
- Your phone or computer does all the work. The Pi only sends the file, so it's safe to use during a print.
- It needs a browser with WebGL 2, which every current one has.
- To stay quick, infill and inner walls are only drawn for the layers near the one you look at.

## Sending a file from Pi Slicer

The **Pi Slicer** tab lists what Pi Slicer has sliced. **Put in a project** copies a file into a project, as a new plate or in the place of one you pick. Pi Slicer 0.6.0 has a link to this on every finished slice. On the same machine it finds MonsterMate by itself, otherwise enter MonsterMate's address in Pi Slicer's settings. **Send to a printer** asks the printer for its state, then shows what that printer can do.

- **The printer Pi Slicer is set up for** gets the full screen: ACE slot, leveling, flow calibration and drying. MonsterMate asks Pi Slicer to do these.
- **Any other printer** gets a plain upload and start. Fill in *Takes files sliced for* in its settings with a part of the slicer's printer name (like `MX Pro`). Files sliced for another printer are refused.
- **Drying** shares one warm box between all slots, so the limit is the lowest of Pi Slicer's presets for the filaments that are loaded. With PLA in one slot, that's 45°C.
- Your last choices are remembered for each printer.
- Only the first ACE's four slots can be picked, because that's what Pi Slicer's start command supports.

Leveling and drying have been used on a real Kobra S1 through Pi Slicer. Flow calibration hasn't been confirmed there yet.

Pi Slicer (port 8090) and Spoolman (port 7912) on the same machine are found on the first start. Otherwise, set their addresses on the **Settings** page.

## The dryer and the spools

- **Dry the filament**, **Change** and **Stop drying** are on the printer's card. They use the printer's own LAN Mode, so it has to be switched on in the printer's network settings. The temperature limit is the same as on the send screen.
- **Change** stops the dryer and starts it again with the new settings. After every press MonsterMate asks the ACE what it's really doing, and says so if that isn't what you asked for.
- **Spool pictures** are filled in steps of 10%: 318 g of a 1,000 g spool is 30%, 160 g is 20%, 140 g is 10%. What a full spool holds comes from Spoolman.
- **The shelf** uses the locations you give your spools in Spoolman, and leaves out the spools that are in an ACE slot. Archive a spool in Spoolman to take it off the shelf.

## The air in your storage box

Is there a temperature and humidity sensor where your spools are? Home Assistant can send its readings, and they show up with the spools in storage. MonsterMate gets no access to Home Assistant for this.

Put this in Home Assistant's `configuration.yaml`, with your own three sensors and MonsterMate's address. If there is a `rest:` block already, add only the part from `- resource` down to that list. Then reload **RESTful entities** under **Developer tools > YAML**.

```yaml
rest:
  - resource: http://raspberrypi.local:8095/api/storage
    method: POST
    scan_interval: 300
    timeout: 15
    headers:
      Content-Type: application/json
      X-MonsterMate: "1"
    payload_template: >-
      {% set seen = [states.sensor.storage_box_temperature, states.sensor.storage_box_humidity] | reject('none') | map(attribute='last_reported') | list %}
      {{ {'temperature': states('sensor.storage_box_temperature'), 'humidity': states('sensor.storage_box_humidity'),
      'unit': state_attr('sensor.storage_box_temperature', 'unit_of_measurement'), 'battery': states('sensor.storage_box_battery'),
      'age': (now() - max(seen)).total_seconds() | round if seen else 0} | to_json }}
    sensor:
      - name: Storage box report
        unique_id: monstermate_storage_report
        value_template: "{{ 'sent' if value_json.ok else 'no reading' }}"
```

Keep the template as it is, apart from the names: while Home Assistant starts, the sensors may not be there yet, and a template that fails then takes every other `rest:` sensor down with it.

A reading older than three hours is shown as old, also when Home Assistant keeps repeating the last value of a sensor with an empty battery.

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
| `app/dryer.py` | The ACE's dryer, by itself |
| `app/storage.py` | The air in the storage box, sent by Home Assistant |
| `app/projects.py` | projects, stages, uploads, zips, and checking files off |
| `app/threemf.py` | what a 3MF says about its plates, and which plate it belongs to |
| `app/gcode.py` | what a sliced file says about itself: time, grams, printer, picture |
| `app/lan.py` | starting a project file over a Kobra's LAN Mode (a copy of Pi Slicer's `ace.py`) |
| `app/sender.py` | the send screen's options, its checks, and sending |
| `app/config.py` | every setting |
| `app/main.py` | the web server and its API |
| `app/static/app.js` | the page |
| `app/guide.py` | reads print settings from your .md files |
| `app/batch.py` | a batch: what the page needs to know, and one plate after the other to Pi Slicer |
| `app/share.py`, `app/static/share.js` | a project for someone else, and such a project coming in |
| `app/static/batch.js`, `layout.js` | the batch screen, and packing parts onto beds |
| `app/static/models.js` | STL files, and handing a plate to Pi Slicer |
| `app/static/shape-worker.js` | compares a printed part with an STL, in the browser |
| `app/static/look.js` | dark or light: what the device says, or your choice in Settings |
| `app/static/icon.svg`, `favicon.svg` | the icon, and the same one without its tile for a browser tab; the PNGs are made from them |
| `app/static/docs.js` | guides, notes and 3MF files on the page |
| `app/static/viewer.js`, `gcode-worker.js` | the 3D view, and its reading of the G-code |
| `app/static/vendor/` | [marked](https://github.com/markedjs/marked) (MIT) and [DOMPurify](https://github.com/cure53/DOMPurify) (Apache-2.0), and the typeface [Michroma](https://github.com/googlefonts/Michroma-font) (OFL-1.1), unchanged, so nothing is loaded from the internet |

### Tests

They run the real app and real ffmpeg against a pretend printer (with its LAN Mode), camera, Pi Slicer and Spoolman (`tests/fake_*.py`), so no printer is needed. Two tests also want Node.js and are skipped without it:

```sh
pip install -r requirements.txt pytest pillow python-multipart websockets
python -m pytest tests
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Not affiliated with Anycubic, FDM Monster or Rinkhals.
