#!/bin/bash
# START-UP REPAIR for the explore stack (2026-12-22), ON THE PI. Called by explore_start.sh when SLAM + Nav2
# are not both active. Seen 22 Dec 15:30: with ~25 processes starting at once a lifecycle reply was lost
# (Fast DDS service matching, see lifecycle_startup.py): slam_toolbox stayed INACTIVE -> no map frame ->
# Nav2's global costmap timed out (60 s) -> Nav2 aborted bring-up -> no goals, the rover never moved.
# The repair only finishes the start-up the launch file asked for (no parameter or algorithm change):
#   1 slam_toolbox, map_saver: configure / activate directly, whatever is missing
#   2 wait for the map -> base_footprint transform
#   3 Nav2: let its own bring-up finish (up to ~70 s); if it aborted or is still not active:
#     RESET + STARTUP to lifecycle_manager_navigation
# At most 2 rounds. Exit 0 = SLAM + Nav2 active, 1 = not (explore_start.sh then stops the run).
# Usage: ./nav_ready.sh [LOG]      (default logs/explore_last.log)
HERE=$(cd "$(dirname "$0")" && pwd)
source $HERE/env.sh >/dev/null
LOG=${1:-$HERE/logs/explore_last.log}
state() { timeout 10 ros2 lifecycle get /$1 2>/dev/null | awk '{print $1}'; }
tf_ok() { timeout 6 ros2 run tf2_ros tf2_echo map base_footprint 2>/dev/null | grep -q Translation; }
nav_call() { timeout $2 ros2 service call /lifecycle_manager_navigation/manage_nodes \
               nav2_msgs/srv/ManageLifecycleNodes "{command: $1}" 2>/dev/null | grep -o "success=[A-Za-z]*"; }
if ! timeout 15 ros2 node list 2>/dev/null | grep -q "^/bt_navigator$"; then
  echo "$(date +%T) Nav2 nodes do not exist (container empty): cannot repair"; exit 1
fi
for round in 1 2; do
  echo "$(date +%T) repair round $round"
  for n in slam_toolbox map_saver; do
    s=$(state $n)
    [ "$s" = unconfigured ] && { echo "  $n: configure"; timeout 30 ros2 lifecycle set /$n configure >/dev/null 2>&1; s=$(state $n); }
    [ "$s" = inactive ] && { echo "  $n: activate"; timeout 30 ros2 lifecycle set /$n activate >/dev/null 2>&1; s=$(state $n); }
    echo "  $n: ${s:-no answer}"
  done
  ok=0; for i in $(seq 1 8); do tf_ok && { ok=1; break; }; sleep 1; done
  [ $ok = 1 ] && echo "  map frame: OK" || { echo "  map frame: MISSING"; continue; }
  for i in $(seq 1 25); do                     # Nav2's own bring-up may still finish now that the map exists
    [ "$(state bt_navigator)" = active ] && break
    [ $round = 1 ] && grep -q "Aborting bringup" $LOG && break
    sleep 1
  done
  if [ "$(state bt_navigator)" != active ]; then
    echo "  Nav2: RESET $(nav_call 3 60)"
    echo "  Nav2: STARTUP $(nav_call 0 120)"
  fi
  if [ "$(state slam_toolbox)" = active ] && [ "$(state bt_navigator)" = active ]; then
    echo "$(date +%T) READY: SLAM + Nav2 active (repair round $round)"; exit 0
  fi
done
echo "$(date +%T) NOT READY after 2 repair rounds"; exit 1
