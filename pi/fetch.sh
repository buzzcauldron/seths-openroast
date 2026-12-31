#!/bin/bash
# On the Mac: copy the roasts from the Pi to this computer.
#   pi/fetch.sh pi@openroast.local
# Nothing is deleted, and newer files here stay.
set -euo pipefail
from="${1:?For example: pi/fetch.sh pi@openroast.local}"
mkdir -p "$HOME/Documents/Openroast/Roasts"
rsync -a --update "$from:Documents/Openroast/Roasts/" "$HOME/Documents/Openroast/Roasts/"
echo "$(ls "$HOME/Documents/Openroast/Roasts/"*.csv | wc -l | tr -d ' ') roasts here now"
