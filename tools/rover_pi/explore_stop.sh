#!/bin/bash
# Stop autonomous exploration (explore_start.sh). Usage: ./explore_stop.sh [NAME|--nosave]
# Halts the rover FIRST (explorer + ESP32 bridge stopped), then saves ~/maps/NAME.* while SLAM
# still runs, then stops everything. Default NAME explore_<date>_<time>.
HERE=$(cd "$(dirname "$0")" && pwd); ROVER_PEER=$(cat $HERE/logs/peer 2>/dev/null); export ROVER_PEER
source $HERE/env.sh; mkdir -p ~/maps
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/|nav2_container|lib/explorer_exploration/|lib/mesh_nodes/explorer_relay"
NAME=${1:-explore_$(date +%m%d_%H%M%S)}
T=$(cat $HERE/logs/explore_timer.pid 2>/dev/null)
[ -n "$T" ] && [ "$T" != "$PPID" ] && kill $T 2>/dev/null; rm -f $HERE/logs/explore_timer.pid
# Halt FIRST: no new goals, and no bridge -> no S commands -> the ESP32 stops the motors within 0.5 s.
# Nav2 stays up until the map is saved: its container holds lifecycle_manager_slam, and killing that
# manager deactivates SLAM Toolbox (no /map left to save - the 2026-12-18 runs 1-3 lost their maps).
echo "halting the rover ..."
S=$(cat $HERE/logs/start_tolerance.pid 2>/dev/null)   # first-goals tolerance helper (start_tolerance.py)
[ -n "$S" ] && ps -p $S -o args= | grep -q "start_tolerance\.py" && kill -TERM $S 2>/dev/null
rm -f $HERE/logs/start_tolerance.pid
pkill -TERM -f "lib/explorer_exploration/(explore_coordinator|frontier_tad_node)" 2>/dev/null
pkill -TERM -f "lib/explorer_bringup/esp32_bridge" 2>/dev/null
sleep 1
if [ -f $HERE/logs/bag.pid ]; then      # recorder: SIGTERM closes the bag cleanly (SIGINT is ignored in background jobs)
  pkill -TERM -f "ros2 bag record -o $HERE/logs/bag_" 2>/dev/null; sleep 4; rm -f $HERE/logs/bag.pid; echo "bag closed"
fi
if [ "$1" != "--nosave" ]; then
  echo "saving ~/maps/$NAME ..."
  timeout -k 2 30 ros2 run nav2_map_server map_saver_cli -f ~/maps/$NAME --ros-args \
      -p map_subscribe_transient_local:=true -p save_map_timeout:=10.0 2>&1 | grep -E "Saving|saved|rror|Failed" | tail -3
  timeout -k 2 20 ros2 service call /slam_toolbox/serialize_map slam_toolbox/srv/SerializePoseGraph \
      "{filename: '$HOME/maps/$NAME'}" 2>&1 | grep -E "result|response" | tail -1
  ls -la ~/maps/$NAME.* 2>/dev/null || echo "NO MAP FILES WRITTEN"
fi
echo "stopping ..."
pkill -TERM -f "python3 distance_logger.py" 2>/dev/null       # if a mesh data collection is running
W=$(cat $HERE/logs/sender_watchdog.pid 2>/dev/null)      # watchdog first, so it cannot restart the sender
[ -n "$W" ] && ps -p $W -o args= | grep -q "sender_watchdog\.py" && kill -TERM $W 2>/dev/null
rm -f $HERE/logs/sender_watchdog.pid
[ -f $HERE/logs/relay.pgid ] && kill -TERM -- -$(cat $HERE/logs/relay.pgid) 2>/dev/null
[ -f $HERE/logs/explore.pgid ] && kill -TERM -- -$(cat $HERE/logs/explore.pgid) 2>/dev/null
for i in $(seq 1 30); do pgrep -f "$NODES" >/dev/null || break; sleep 0.5; done
pgrep -f "$NODES" >/dev/null && { echo "(still alive -> SIGKILL)"; pkill -KILL -f "$NODES"; }
pgrep -f "$NODES" >/dev/null && echo "WARNING: something still running" || echo "stopped, nothing left running"
# The discovery server stays up while rover_supervisor.py runs (it owns it: the laptop's link to the Pi).
if ! pgrep -f "rover_supervisor.py" >/dev/null; then
  pkill -TERM -f "fast-discovery-server -i 0 -l" 2>/dev/null && echo "discovery server stopped"
fi
rm -f $HERE/logs/net_mode $HERE/logs/peer $HERE/logs/relay.pgid
