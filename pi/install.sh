#!/bin/bash
# Makes this Raspberry Pi a roasting computer. Run it in ~/openroast on the Pi:
#   pi/install.sh          with the real roaster
#   pi/install.sh --try    with a simulated one
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$PWD" = "$HOME/openroast" ] || { echo "Put this folder at $HOME/openroast first."; exit 1; }
[ "$(id -u)" != 0 ] || { echo "Run this as your own user, not as root."; exit 1; }
[ "$(getconf LONG_BIT)" = 64 ] || { echo "This needs the 64-bit Raspberry Pi OS."; exit 1; }
. /etc/os-release
[ "${VERSION_ID:-0}" -ge 13 ] || { echo "This needs Raspberry Pi OS based on Debian 13 (Trixie) or later."; exit 1; }
mock=0; [ "${1:-}" = --try ] && mock=1

sudo apt-get update
sudo apt-get install -y --no-install-recommends python3-venv avahi-daemon \
    libgl1 libegl1 libglib2.0-0t64 libfontconfig1 libdbus-1-3 libxkbcommon0 \
    fonts-dejavu-core
[ -d venv ] || python3 -m venv venv
venv/bin/pip install --quiet -r docker/requirements.txt

# The roaster, the thermometer and the keys, without being root.
sudo usermod -aG dialout,input "$USER"
sudo install -m 644 99-openroast.rules /etc/udev/rules.d/
sed -e "s|@USER@|$USER|; s|@HOME@|$HOME|; s|@MOCK@|$mock|" pi/openroast.service |
    sudo tee /etc/systemd/system/openroast.service >/dev/null
venv/bin/python -m openroast --self-test

if [ -d /run/systemd/system ]; then
    sudo udevadm control --reload && sudo udevadm trigger
    sudo systemctl daemon-reload
    sudo systemctl enable openroast
    if ls "$HOME"/Documents/Openroast/*session.json >/dev/null 2>&1; then
        echo "A roast is under way. Restart the Pi when it is over."; exit 0
    fi
    sudo systemctl restart openroast
    sleep 8
    systemctl is-active openroast
    venv/bin/python -m openroast --phone-address
fi
