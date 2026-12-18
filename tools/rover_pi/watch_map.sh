#!/bin/bash
# LAPTOP: live view of the SLAM map built on the Pi (no mesh needed, plain Wi-Fi SSH).
# Copies ~/rover_tests/logs/map_live.png from the Pi every 3 s and shows it (eog reloads on change).
# Usage: ~/ros2_ws/tools/rover_pi/watch_map.sh [pi_address]     Ctrl+C to stop.
PI=${1:-10.91.121.79}
OUT=~/ros2_ws/data/maps; mkdir -p $OUT
F=$OUT/map_live.png
opened=0
while true; do
  if scp -q -o ConnectTimeout=5 fyp@$PI:rover_tests/logs/map_live.png $F.tmp 2>/dev/null; then
    mv -f $F.tmp $F
    [ $opened = 0 ] && { (eog $F >/dev/null 2>&1 &); opened=1; echo "viewer opened: $F"; }
  fi
  sleep 3
done
