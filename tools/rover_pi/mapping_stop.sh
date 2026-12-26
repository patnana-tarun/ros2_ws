#!/bin/bash
# Save the SLAM map and stop mapping. Usage: ./mapping_stop.sh [NAME]   (default map_<date>_<time>)
# Writes ~/maps/NAME.pgm + .yaml (map_saver) and NAME.posegraph + .data (SLAM Toolbox, to continue later).
# ./mapping_stop.sh --nosave  stops without saving.
HERE=$(cd "$(dirname "$0")" && pwd); source $HERE/env.sh; mkdir -p ~/maps
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/|lib/mesh_nodes/explorer_relay"
NAME=${1:-map_$(date +%m%d_%H%M%S)}
if [ "$1" != "--nosave" ]; then
  echo "saving ~/maps/$NAME ..."
  timeout -k 2 30 ros2 run nav2_map_server map_saver_cli -f ~/maps/$NAME --ros-args \
      -p map_subscribe_transient_local:=true -p save_map_timeout:=10.0 2>&1 | grep -E "Saving|saved|rror|Failed" | tail -3
  timeout -k 2 20 ros2 service call /slam_toolbox/serialize_map slam_toolbox/srv/SerializePoseGraph \
      "{filename: '$HOME/maps/$NAME'}" 2>&1 | grep -E "result|response" | tail -1
  ls -la ~/maps/$NAME.* 2>/dev/null || echo "NO MAP FILES WRITTEN"
  cp -f $HERE/logs/map_live.png ~/maps/$NAME.live.png 2>/dev/null
fi
echo "stopping ..."
pkill -TERM -f "python3 distance_logger.py" 2>/dev/null       # if a data collection is running
[ -f $HERE/logs/map_live.pid ] && kill -TERM $(cat $HERE/logs/map_live.pid) 2>/dev/null
W=$(cat $HERE/logs/sender_watchdog.pid 2>/dev/null)      # watchdog first, so it cannot restart the sender
[ -n "$W" ] && ps -p $W -o args= | grep -q "sender_watchdog\.py" && kill -TERM $W 2>/dev/null
rm -f $HERE/logs/sender_watchdog.pid
[ -f $HERE/logs/relay.pgid ] && kill -TERM -- -$(cat $HERE/logs/relay.pgid) 2>/dev/null
[ -f $HERE/logs/mapping.pgid ] && kill -TERM -- -$(cat $HERE/logs/mapping.pgid) 2>/dev/null
for i in $(seq 1 30); do pgrep -f "$NODES" >/dev/null || break; sleep 0.5; done
pgrep -f "$NODES" >/dev/null && { echo "(still alive -> SIGKILL)"; pkill -KILL -f "$NODES"; }
pgrep -f "$NODES|map_live.py" >/dev/null && echo "WARNING: something still running" || echo "stopped, nothing left running"
# The discovery server stays up while rover_supervisor.py runs (it owns it: the laptop's link to the Pi).
if ! pgrep -f "rover_supervisor.py" >/dev/null; then
  pkill -TERM -f "fast-discovery-server -i 0 -l" 2>/dev/null && echo "discovery server stopped"
fi
rm -f $HERE/logs/net_mode $HERE/logs/relay.pgid     # back to the Pi-only default
