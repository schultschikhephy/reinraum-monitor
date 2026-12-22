#!/bin/bash
set -uo pipefail
cd /opt/reinraum
xset s off
xset s noblank
xset -dpms
xsetroot -solid black
# Keep X alive; the independent reinraum.service owns player, GPIO and CEC.
while true; do
    sleep 60
done
