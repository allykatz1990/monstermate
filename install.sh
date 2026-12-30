#!/usr/bin/env bash
# =============================================================================
# install.sh: set up MonsterMate on a Raspberry Pi (or any 64-bit Linux box).
#
#   sudo ./install.sh               install, or update an existing install
#   sudo ./install.sh --yes         no questions; use what it finds and defaults
#   sudo ./install.sh --uninstall   stop and remove it (asks about your time lapses)
#
# Safe to run again: it keeps .env, your settings and your time lapses.
# It needs Docker and touches nothing but its own container and this folder.
# =============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$APP_DIR/.env"
COMPOSE=(docker compose -f "$APP_DIR/docker-compose.yml" --project-directory "$APP_DIR")
YES=0; MODE=install
for a in "$@"; do case "$a" in
  --yes|-y) YES=1 ;; --uninstall) MODE=uninstall ;;
  -h|--help) sed -n '2,13p' "$0"; exit 0 ;; *) echo "Unknown option: $a"; exit 1 ;; esac; done

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31mSetup stopped:\033[0m %s\n' "$*" >&2; exit 1; }
# ask "Question" "default": prints the answer. Enter keeps the default.
ask()  { local r=""; if [[ $YES -eq 0 ]]; then read -r -p "  $1 [${2:-skip}]: " r </dev/tty || true; fi; echo "${r:-${2:-}}"; }
# tidy "address": drops spaces, quotes, invisible characters and a last slash that
# pasting can add, and puts http:// in front if it's missing.
tidy() { local u; u="$(LC_ALL=C tr -cd 'A-Za-z0-9:/._?&=%~@+-' <<<"$1")"; [[ -z $u || $u == *://* ]] || u="http://$u"; echo "${u%/}"; }
answers() { curl -fsS -m 6 -o /dev/null "$1" 2>/dev/null; }

[[ $EUID -eq 0 ]] || die "run it with sudo:  sudo ./install.sh"
docker compose version >/dev/null 2>&1 || die "Docker with the compose plugin is needed. See https://docs.docker.com/engine/install/"

if [[ $MODE == uninstall ]]; then
  say "Removing MonsterMate"
  "${COMPOSE[@]}" down 2>/dev/null || true
  docker image rm monstermate:local >/dev/null 2>&1 || true
  ok "Container and image removed"
  if [[ -d "$APP_DIR/data" ]]; then
    read -r -p "  Also delete your settings and ALL time lapses in $APP_DIR/data? [y/N]: " r </dev/tty || r=n
    if [[ $r == [yY]* ]]; then rm -r -- "$APP_DIR/data"; ok "Deleted"; else ok "Kept $APP_DIR/data"; fi
  fi
  exit 0
fi

# --- Questions, only the first time -------------------------------------------
if [[ ! -f $ENV_FILE ]]; then
  say "1/3 A few questions (press Enter to accept)"
  # SpoolTag and Pi Slicer on this machine already know the printer's address.
  found=""
  for c in spooltag pislicer; do
    [[ -n $found ]] || found="$(docker exec "$c" printenv MOONRAKER_URL 2>/dev/null || true)"
  done
  [[ -z $found ]] || ok "Found your printer's address in another app"
  while :; do
    PRINTER_URL="$(tidy "$(ask "Printer address (Moonraker), like http://192.168.1.20:7125" "$found")")"
    [[ -n $PRINTER_URL ]] || { warn "Skipped. Add a printer on the Settings page."; break; }
    answers "${PRINTER_URL%/}/server/info" && { ok "The printer answered"; break; }
    warn "The printer didn't answer. Is it on?"
    [[ $YES -eq 0 && "$(ask "Use this address anyway? y/n" "y")" == n* ]] || break
  done
  PRINTER_NAME="$(ask "Name for this printer" "Kobra S1")"
  CAMERA_STREAM_URL="$(tidy "$(ask "Camera live address, like http://192.168.1.30:8080" "")")"
  # ESPHome cameras: live on one port, stills on the next.
  guess="$(sed -nE 's#^(https?://[^/:]+):([0-9]+)/?$#\1 \2#p' <<<"$CAMERA_STREAM_URL" | awk 'NF==2{print $1":"$2+1}')"
  CAMERA_SNAPSHOT_URL="$(tidy "$(ask "Camera still address" "$guess")")"
  if [[ -n $CAMERA_SNAPSHOT_URL ]]; then
    answers "$CAMERA_SNAPSHOT_URL" && ok "The camera answered" || warn "The camera didn't answer. You can fix the address on the Settings page."
  fi
  PORT=8095
  while ss -ltnH "( sport = :$PORT )" 2>/dev/null | grep -q .; do PORT=$((PORT + 1)); done
  umask 077
  cat > "$ENV_FILE" <<EOF
# Written by install.sh. The printer and camera lines only matter on the first
# start; change them later on the Settings page. See .env.example for more.
PORT=$PORT
PUID=${SUDO_UID:-1000}
PGID=${SUDO_GID:-1000}
PRINTER_NAME=$PRINTER_NAME
PRINTER_URL=${PRINTER_URL%/}
CAMERA_STREAM_URL=$CAMERA_STREAM_URL
CAMERA_SNAPSHOT_URL=$CAMERA_SNAPSHOT_URL
EOF
  umask 022
else
  say "1/3 Keeping your settings"
fi
# Read single values instead of running the file: names may hold spaces.
val() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -1; }
PORT="$(val PORT)"; PORT="${PORT:-8095}"

say "2/3 Building and starting (a few minutes the first time)"
mkdir -p "$APP_DIR/data"
chown "$(val PUID):$(val PGID)" "$APP_DIR/data"
"${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d

say "3/3 Checking"
for _ in $(seq 1 30); do answers "http://localhost:$PORT/api/health" && break; sleep 1; done
answers "http://localhost:$PORT/api/health" || die "it didn't start. See: sudo docker logs monstermate"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
ok "Running. Open it at  http://${IP:-$(hostname)}:$PORT"
echo
echo "  Update later:  git pull && sudo ./install.sh --yes"
echo "  Remove it:     sudo ./install.sh --uninstall"
