#!/bin/bash
# Fix for FDM Monster 2.1.2 showing a Moonraker printer going online and offline.
# Moonraker sends only the fields that changed. FDM Monster swaps in that partial piece
# whole, loses the printer's state, and shows it offline until its next full read.
# This copies that one file out, fixes the merge and mounts the fixed copy back in.
# Undo: delete the moonraker-websocket line from docker-compose.yml, then: sudo docker compose up -d
set -e
cd ~/fdm-monster    # the folder with the docker-compose.yml next to this script
F=$(sudo docker exec fdm-monster sh -c 'find / -path /proc -prune -o -name moonraker-websocket.adapter.js -print 2>/dev/null' | head -1)
[ -n "$F" ] || { echo "File not found, nothing changed"; exit 1; }
sudo docker cp "fdm-monster:$F" fixed.js
sudo chown "$USER" fixed.js && chmod 644 fixed.js
python3 - <<'EOF'
s = open("fixed.js").read()
old = "this.printerObjects.status = {\n\t\t\t\t\t...this.printerObjects.status,\n\t\t\t\t\t...data\n\t\t\t\t};"
new = "const m = { ...this.printerObjects.status };\n\t\t\t\tfor (const [k, v] of Object.entries(data)) m[k] = { ...m[k], ...v };\n\t\t\t\tthis.printerObjects.status = m;"
if new in s:
    print("Already fixed")
elif s.count(old) != 1:
    raise SystemExit("Different version of the file, nothing changed")
else:
    open("fixed.js", "w").write(s.replace(old, new))
    print("Fixed")
EOF
mv fixed.js moonraker-websocket.adapter.js
grep -q "moonraker-websocket" docker-compose.yml || { cp docker-compose.yml docker-compose.yml.bak; sed -i "s#^      - database:/app/database.*#&\n      - ./moonraker-websocket.adapter.js:$F:ro#" docker-compose.yml; }
sudo docker compose up -d --force-recreate
