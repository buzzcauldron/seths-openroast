#!/bin/bash
# On the Mac: copy this version, and your recipes, roasts and alarms, to the Pi.
#   pi/send.sh pi@openroast.local
# Nothing on the Pi is deleted, and newer recipes there stay.
set -euo pipefail
to="${1:?For example: pi/send.sh pi@openroast.local}"
cd "$(dirname "$0")/.."
rsync -a --exclude venv --exclude dist --exclude build --exclude .git \
    --exclude __pycache__ ./ "$to:openroast/"
ssh "$to" 'mkdir -p Documents/Openroast'
for name in Recipes Roasts alarms.json beans.json; do
    [ ! -e "$HOME/Documents/Openroast/$name" ] ||
        rsync -a --update "$HOME/Documents/Openroast/$name" "$to:Documents/Openroast/"
done
echo "Now on the Pi: openroast/pi/install.sh"
