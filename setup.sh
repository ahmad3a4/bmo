#!/usr/bin/env bash
# =============================================================================
#  BMO setup for the Raspberry Pi 5 (Raspberry Pi OS, 64-bit)
#
#    bash setup.sh          asks a few questions
#    bash setup.sh --yes    asks nothing: no Ollama, no start at boot
#
#  Run it as your normal user. It is safe to run again: it keeps your settings,
#  voices and sounds, and only adds what is missing.
# =============================================================================
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$DIR/myenv"
PY="$VENV/bin/python"
VOICE="en_GB-alan-medium"
VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/alan/medium"
OLLAMA_MODEL="llama3.2:3b"
NEED_MB=4000

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; CYAN='\033[0;36m'; NC='\033[0m'
step() { echo -e "\n${CYAN}▸ $1${NC}"; }
ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
warn() { echo -e "  ${YELLOW}!${NC} $1"; SKIPPED+=("$1"); }
die()  { echo -e "\n${RED}✗ $1${NC}\n  Fix that and run setup.sh again; it continues where it stopped." >&2; exit 1; }
SKIPPED=()

YES=0
case "${1:-}" in
    --yes|-y) YES=1 ;;
    "") ;;
    *) sed -n '3,10s/^# \{0,1\}//p' "$0"; exit 1 ;;
esac
ask() {   # ask "Question?"  (Enter and --yes mean no)
    [ "$YES" = 1 ] && return 1
    local reply
    read -r -p "  $1 [y/N] " reply || return 1
    [[ "$reply" =~ ^[Yy] ]]
}

echo -e "${CYAN}BMO setup${NC}: $DIR"

# ── Can this work here? ───────────────────────────────────────────────────────
[ "$(id -u)" != 0 ] || die "Run this as your normal user, not with sudo. It asks for your password when needed."
command -v apt-get >/dev/null || die "This needs Raspberry Pi OS or another Debian system."
[ "$(uname -m)" = aarch64 ] || warn "This isn't a 64-bit Raspberry Pi ($(uname -m)); some packages may not fit."
FREE_MB="$(df -Pm "$DIR" | awk 'NR==2 {print $4}')"
if [ ! -x "$PY" ] && [ "$FREE_MB" -lt "$NEED_MB" ]; then
    die "BMO needs about $((NEED_MB / 1000)) GB of free space, and there is $FREE_MB MB."
fi

# ── System packages ───────────────────────────────────────────────────────────
step "System packages (this may ask for your password)"
sudo apt-get update -qq || warn "Couldn't refresh the package list."
sudo apt-get install -y -qq python3-venv python3-dev python3-tk build-essential libportaudio2 \
    alsa-utils ffmpeg sox espeak curl fonts-noto-core \
    || die "The system packages could not be installed."
ok "Sound, screen and build tools"
# One at a time: a name another Debian version doesn't have must not stop the rest.
for extra in "rpicam-apps:the camera" "adb:Android TV control" "cec-utils:TV control over HDMI" \
             "mpv:lo-fi mode" "chromium:posting to Instagram"; do
    if sudo apt-get install -y -qq "${extra%%:*}" >/dev/null 2>&1; then
        ok "${extra%%:*} (${extra#*:})"
    else
        warn "${extra%%:*} couldn't be installed: no ${extra#*:}."
    fi
done

# ── Python packages ───────────────────────────────────────────────────────────
step "Python packages (10 minutes or more the first time)"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "BMO needs Python 3.11 or newer."
if ! "$PY" -c "" 2>/dev/null; then
    [ ! -e "$VENV" ] || die "$VENV is there but doesn't work. Move it away first."
    python3 -m venv "$VENV" || die "Couldn't create the Python environment."
fi
# The exact versions BMO was tested with; another Python may not have all of them.
PINS=()
if "$PY" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))'; then
    PINS=(-c "$DIR/constraints.txt")
fi
PIP=("$PY" -m pip --disable-pip-version-check install --quiet)
"${PIP[@]}" "${PINS[@]}" -r "$DIR/requirements.txt" || die "The Python packages could not be installed."
"${PIP[@]}" "${PINS[@]}" --no-deps -r "$DIR/requirements-nodeps.txt" || warn "mediapipe couldn't be installed: no gestures."
ok "Installed in $VENV"

# ── Voices and sounds ─────────────────────────────────────────────────────────
fetch() {   # fetch URL FILE: all or nothing, so a cut-off download can't pass as complete
    [ -s "$2" ] && return 0
    curl -fL --retry 3 --progress-bar -o "$2.part" "$1" && mv "$2.part" "$2" || { rm -f "$2.part"; return 1; }
}
step "Voice"
mkdir -p "$DIR/voices" "$DIR/data"
if fetch "$VOICE_URL/$VOICE.onnx" "$DIR/voices/$VOICE.onnx" && fetch "$VOICE_URL/$VOICE.onnx.json" "$DIR/voices/$VOICE.onnx.json"; then
    ok "$VOICE"
else
    warn "The voice didn't download: BMO speaks with espeak until you run setup.sh again."
fi

# ── Settings ──────────────────────────────────────────────────────────────────
step "Your settings"
if [ "$YES" = 1 ]; then "$PY" "$DIR/bmo/tools/first_setup.py" --defaults; else "$PY" "$DIR/bmo/tools/first_setup.py"; fi \
    || die "config.json wasn't made."
if "$PY" -c 'import json,sys; sys.exit(json.load(open(sys.argv[1])).get("language") not in ("arabic","auto"))' \
        "$DIR/config.json" 2>/dev/null; then
    bash "$DIR/download_arabic_voice.sh" || warn "The offline Arabic voice didn't download."
fi

# ── Optional: a brain without internet ────────────────────────────────────────
step "Extras"
if command -v ollama >/dev/null; then
    ok "Ollama is already here"
elif ask "Install Ollama, so BMO can still chat when the internet is down? (over 2 GB)"; then
    if curl -fsSL https://ollama.com/install.sh | sh && ollama pull "$OLLAMA_MODEL"; then
        ok "Ollama with $OLLAMA_MODEL"
    else
        warn "Ollama couldn't be installed: BMO needs the internet to chat."
    fi
fi

# ── Optional: start with the Pi ───────────────────────────────────────────────
if ask "Start BMO by itself when the Pi starts?"; then
    # Installs from before BMO had its name: two copies fight over the microphone.
    if [ -e /etc/systemd/system/aria.service ]; then
        sudo systemctl disable --now aria.service && sudo rm /etc/systemd/system/aria.service && ok "Removed the old aria service"
    fi
    if [ "$(systemctl get-default 2>/dev/null)" = graphical.target ]; then
        mkdir -p "$HOME/.config/autostart"
        cat > "$HOME/.config/autostart/bmo.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=BMO
Comment=Starts BMO with its face on screen
Exec=systemd-cat -t bmo "$PY" "$DIR/aria.py"
EOF
        ok "BMO starts with the desktop. Its log: journalctl -t bmo -f"
    else
        sudo loginctl enable-linger "$USER"      # the sound system runs without a login
        sudo tee /etc/systemd/system/bmo.service >/dev/null <<EOF
[Unit]
Description=BMO voice assistant
Wants=network-online.target
After=network-online.target sound.target

[Service]
User=$USER
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1 XDG_RUNTIME_DIR=/run/user/$(id -u)
ExecStart="$PY" "$DIR/aria.py" --headless
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
        sudo systemctl daemon-reload && sudo systemctl enable bmo.service && ok "BMO starts at boot. Its log: journalctl -u bmo -f" \
            || warn "The bmo service couldn't be installed."
    fi
fi

# ── Did it work? ──────────────────────────────────────────────────────────────
step "Checking"
cd "$DIR" && "$PY" aria.py --test 2>/dev/null; READY=$?
[ "${#SKIPPED[@]}" = 0 ] || { echo -e "\nDuring setup:"; printf '  ! %s\n' "${SKIPPED[@]}"; }
cat <<EOF

Next:
  cd $DIR && myenv/bin/python aria.py       start BMO, then say "hey bmo"
  "remember my voice as <your name>"        so private things stay yours
  README.md, "Optional pieces"              Spotify, Gmail, TV, PC, Instagram
EOF
exit "$READY"
