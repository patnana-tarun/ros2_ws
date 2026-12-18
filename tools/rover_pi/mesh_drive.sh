#!/bin/bash
# ONE COMMAND over the mesh: discovery server (on the Pi) + SLAM + explorer_relay (the SENDING to the laptop),
# then the drive keys. Run FROM THE LAPTOP (needs a terminal for the keys):
#     ssh -t fyp@192.168.123.2 ~/rover_tests/mesh_drive.sh
# Mesh must be on first (laptop, then Pi: sudo ~/demo_com/start-mesh.sh). Rover STILL ~15 s at the start.
# Keys: w fwd, x rev, a/d arcs, q/e spin (avoid), s/space STOP, Esc quit (auto stop after 8 s without a key).
# Re-running it while SLAM is up skips the start and goes straight to the keys.
# Recording is separate, on the laptop: ~/ros2_ws/tools/rover_pi/mesh_collect.sh start | stop
HERE=$(cd "$(dirname "$0")" && pwd)
if pgrep -f "lib/slam_toolbox/" >/dev/null; then
  echo "SLAM already running ($(cat $HERE/logs/net_mode 2>/dev/null)) - straight to driving"
else
  $HERE/mapping_start.sh --mesh || exit 1
fi
echo; echo "=== DRIVING (Esc to quit) ==="
$HERE/drive_keys.sh "$@"
echo
read -r -p "Driving ended. [Enter] keep SLAM running | s = save map + stop | x = stop without saving: " a
case "$a" in
  s|S) read -r -p "map name: " nm; $HERE/mapping_stop.sh "${nm:-map_$(date +%m%d_%H%M%S)}" ;;
  x|X) $HERE/mapping_stop.sh --nosave ;;
  *)   echo "SLAM + relay still running. Drive again: same command | stop: ~/rover_tests/mapping_stop.sh NAME|--nosave" ;;
esac
