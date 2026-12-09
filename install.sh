#!/usr/bin/env bash
# Install the Monsters & Memories hand-drawn atlas on macOS or Linux, and keep it up to date.
#
#   ./install.sh               normal install
#   ./install.sh --yes --no-pdf  unattended, skip print PDFs
#   ./install.sh --uninstall   remove the daily update job (and optionally the built files)
#   ./install.sh --wiki-sync=user@server --wiki-sync-dir=/home/user/mnmtitan
#                              also send this computer's wiki cache to a server weekly (README: Hosting)
#   ./install.sh --wiki-offline  on a server the wiki won't answer: use the cache other computers send
#
# Checks for Python 3.10+, Git and Chrome/Chromium/Edge (offers to install what's missing with Homebrew, apt, dnf
# or pacman), creates a private Python environment in .venv, builds the atlas, and adds a daily cron job that
# checks the online sources and rebuilds only when something changed.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
YES=0; NOPDF=0; NOSCHED=0; SKIPBUILD=0; UNINSTALL=0; UPDATE_TIME="30 6"
WIKISYNC=""; WIKISYNC_DIR="~/mnmtitan"; WIKISYNC_KEY="$HOME/.ssh/mnmtitan_wiki_sync"; WIKIOFFLINE=0
for a in "$@"; do
  case "$a" in
    --yes|-y) YES=1 ;; --no-pdf) NOPDF=1 ;; --no-schedule) NOSCHED=1 ;; --skip-build) SKIPBUILD=1 ;;
    --uninstall) UNINSTALL=1 ;; --wiki-offline) WIKIOFFLINE=1 ;;
    --wiki-sync=*) WIKISYNC="${a#*=}" ;; --wiki-sync-dir=*) WIKISYNC_DIR="${a#*=}" ;;
    --wiki-sync-key=*) WIKISYNC_KEY="${a#*=}" ;;
    *) echo "Unknown option: $a"; exit 2 ;;
  esac
done
CRON_TAG="# mnmtitan-update"
SYNC_TAG="# mnmtitan-wiki-sync"

say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[36m== %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
ask()  { # ask "question" default(y/n)
  local d="${2:-y}"; [ "$YES" = 1 ] && { [ "$d" = y ]; return; }
  local hint="[Y/n]"; [ "$d" = n ] && hint="[y/N]"
  read -r -p "$1 $hint " r || true; r="${r:-$d}"; [[ "$r" =~ ^[Yy] ]]
}
pkg_install() { # pkg_install <brew> <apt> <dnf> <pacman>
  if command -v brew >/dev/null; then brew install "$1"
  elif command -v apt-get >/dev/null; then sudo apt-get update && sudo apt-get install -y $2
  elif command -v dnf >/dev/null; then sudo dnf install -y $3
  elif command -v pacman >/dev/null; then sudo pacman -S --noconfirm $4
  else return 1; fi
}

if [ "$UNINSTALL" = 1 ]; then
  step "Removing the daily update job"
  (crontab -l 2>/dev/null | grep -v -e "$CRON_TAG" -e "$SYNC_TAG") | crontab - || true
  ok "Removed."
  if ask "Also delete the built maps, downloaded data and Python environment (out, src, .venv, logs)?" n; then
    rm -rf out src .venv logs; ok "Deleted."
  fi
  exit 0
fi

ok "Monsters & Memories hand-drawn atlas - installer"
say "Folder: $ROOT"

step "Checking Python (3.10 or newer)"
find_python() {
  for p in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
      command -v "$p"; return 0; fi
  done; return 1
}
PY="$(find_python || true)"
if [ -z "$PY" ]; then
  warn "Python 3.10+ not found."
  if ask "Install it now?"; then pkg_install python@3.12 "python3 python3-venv python3-pip" "python3 python3-pip" "python python-pip" || true; fi
  PY="$(find_python || true)"
  [ -z "$PY" ] && { warn "Please install Python 3.10+ from https://www.python.org/downloads/ and run this again."; exit 1; }
fi
# Debian/Ubuntu ship venv separately
if ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
  warn "Python's venv module is missing."; ask "Install it now?" && pkg_install python@3.12 python3-venv python3 python || true
fi
ok "Using Python: $PY"

step "Checking Git"
if ! command -v git >/dev/null; then
  warn "Git not found (needed to download and update the map data)."
  if ask "Install Git now?"; then
    if [ "$(uname)" = Darwin ] && ! command -v brew >/dev/null; then xcode-select --install || true
    else pkg_install git git git git || true; fi
  fi
  command -v git >/dev/null || { warn "Please install Git (https://git-scm.com/downloads) and run this again."; exit 1; }
fi
ok "Using Git: $(command -v git)"

step "Checking for Chrome / Chromium / Edge (used to make PNGs and PDFs)"
BROWSER=""
for b in "/Applications/Google Chrome.app" "/Applications/Microsoft Edge.app" "/Applications/Chromium.app"; do [ -e "$b" ] && BROWSER="$b"; done
for b in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge msedge; do command -v "$b" >/dev/null && BROWSER="$b"; done
if [ -n "$BROWSER" ]; then ok "Found: $BROWSER"
else
  warn "No Chromium-based browser found."
  if ask "Install Chromium now? (otherwise PNG/PDF export is skipped)"; then
    if command -v brew >/dev/null; then brew install --cask chromium || true
    else pkg_install chromium chromium chromium chromium || true; fi
  fi
  BROWSER="$(command -v chromium || command -v chromium-browser || true)"
  [ -z "$BROWSER" ] && NOPDF=1
fi

step "Setting up the private Python environment (.venv)"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
.venv/bin/python -m pip install --disable-pip-version-check -q --upgrade -r requirements.txt
ok "Python packages are up to date."

step "Settings"
WANTPDF=true; [ "$NOPDF" = 1 ] && WANTPDF=false
if [ "$NOPDF" = 0 ] && [ "$YES" = 0 ]; then ask "Make print-ready PDFs too? (adds 20-40 minutes to each full rebuild)" y || WANTPDF=false; fi
WANTPNG=true; [ -z "$BROWSER" ] && WANTPNG=false
.venv/bin/python - "$WANTPDF" "$WANTPNG" "$WIKIOFFLINE" "$WIKISYNC" "$WIKISYNC_KEY" <<'EOF'
import json, sys, pathlib
p = pathlib.Path('atlas.config.json')
c = json.loads(p.read_text()) if p.exists() else {}
c['pdf'] = sys.argv[1] == 'true'; c['png'] = sys.argv[2] == 'true'
c.setdefault('papers', ['letter', 'a4', 'tabloid', 'a3']); c.setdefault('drops', True)
if sys.argv[3] == '1': c['wiki_online'] = False
if sys.argv[4]: c['wiki_push'] = {'target': sys.argv[4], 'key': sys.argv[5]}
p.write_text(json.dumps(c, indent=1))
EOF
say "Saved atlas.config.json (PDFs: $WANTPDF)"

if [ "$SKIPBUILD" = 0 ]; then
  step "Building the atlas (downloads the latest map and wiki data first)"
  [ "$WANTPDF" = true ] && warn "This first build includes PDFs and can take 30-60 minutes."
  .venv/bin/python build.py
fi

if [ "$NOSCHED" = 0 ]; then
  step "Scheduling a daily update check (06:30)"
  mkdir -p logs
  LINE="$UPDATE_TIME * * * cd \"$ROOT\" && \"$ROOT/.venv/bin/python\" build.py --update --log $CRON_TAG"
  { crontab -l 2>/dev/null | grep -v "$CRON_TAG" || true; echo "$LINE"; } | crontab -   # empty crontab is fine
  ok "Added to your crontab (see: crontab -l). Log: $ROOT/logs/update.log"
fi

if [ -n "$WIKISYNC" ]; then
  step "Setting up the weekly wiki sync to $WIKISYNC (Sundays 05:00)"
  command -v ssh >/dev/null && command -v ssh-keygen >/dev/null || { warn "ssh / ssh-keygen are missing; install the OpenSSH client and run this again."; exit 1; }
  if [ ! -f "$WIKISYNC_KEY" ]; then
    mkdir -p "$(dirname "$WIKISYNC_KEY")"
    ssh-keygen -t ed25519 -N "" -C "mnmtitan-wiki-sync@$(hostname)" -f "$WIKISYNC_KEY" -q
    ok "Created key $WIKISYNC_KEY"
  fi
  LINE="0 5 * * 0 cd \"$ROOT\" && \"$ROOT/.venv/bin/python\" build.py --wiki-sync --log $SYNC_TAG"
  { crontab -l 2>/dev/null | grep -v "$SYNC_TAG" || true; echo "$LINE"; } | crontab -
  ok "Added to your crontab."
  say ""
  warn "One step on the server: add this line to the atlas user's ~/.ssh/authorized_keys"
  warn "(it lets this key send the wiki cache and nothing else):"
  say ""
  say "command=\"$WIKISYNC_DIR/.venv/bin/python $WIKISYNC_DIR/tools/receive_wiki_cache.py\",restrict $(cat "$WIKISYNC_KEY.pub")"
  say ""
  warn "and run the server's installer with --wiki-offline (or set \"wiki_online\": false in its atlas.config.json)."
  if [ "$YES" = 0 ] && ask "Is the key on the server already? Send the wiki cache now to test?" n; then
    .venv/bin/python build.py --wiki-sync && ok "Sent." || warn "The test send failed; see above. The weekly job will keep trying."
  fi
fi

if [ "$(uname)" = Linux ]; then
  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/mnmtitan.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=MnM Titan
Comment=Monsters & Memories hand-drawn atlas
Exec=xdg-open "$ROOT/out/index.html"
Icon=applications-science
Terminal=false
EOF
  ok "Added 'MnM Titan' to your applications menu."
fi

echo
ok "All set!"
say "Open the atlas: $ROOT/out/index.html"
say "It checks for new data every day; see logs/update.log for what it did."
if [ "$YES" = 0 ] && [ "$SKIPBUILD" = 0 ] && [ -f out/index.html ] && ask "Open the atlas now?"; then
  if command -v open >/dev/null; then open out/index.html; else xdg-open out/index.html >/dev/null 2>&1 || true; fi
fi
