#!/bin/sh
# Start the virtual display, window manager and browser bridge, then the app.
set -e
rm -f /tmp/.X0-lock
Xvfb :0 -screen 0 "${SCREEN_SIZE:-1280x720}x24" -nolisten tcp &
i=0
until [ -S /tmp/.X11-unix/X0 ]; do
    i=$((i + 1))
    [ "$i" -lt 50 ] || { echo "Xvfb did not start" >&2; exit 1; }
    sleep 0.2
done
openbox &
x11vnc -display :0 -localhost -nopw -forever -shared -quiet -bg -o /tmp/x11vnc.log
websockify --web /usr/share/novnc 6080 127.0.0.1:5900 &
exec python -m openroast
