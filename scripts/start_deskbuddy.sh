#!/usr/bin/env bash
# Start DeskBuddy on the robot: real hardware + cat display + cat sounds + web app for phones.
# --host lan: the web app answers on whatever network the Pi is on (home Wi-Fi, phone hotspot)
# at http://<pi-address>:8000 or http://raspberrypi.local:8000. The address and pairing code
# are shown on the robot screen for 3 minutes after start (tap the robot 4 times to show again).
# If it crashes it restarts after 5 s; a normal stop (Ctrl+C, pkill -f web_app.py) ends it.
# Extra args are passed on, e.g.  scripts/start_deskbuddy.sh --port 8001
cd "$(dirname "$0")/.." || exit 1
while true; do
    python3 web_app.py --hardware --config config.deskbuddy.json --display --sound --host lan "$@"
    code=$?
    [ "$code" -eq 0 ] && exit 0
    echo "$(date '+%F %T') DeskBuddy exited with code $code; restarting in 5 s" >&2
    sleep 5
done
