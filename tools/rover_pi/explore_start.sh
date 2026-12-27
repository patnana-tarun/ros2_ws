#!/bin/bash
# AUTONOMOUS EXPLORATION on the Pi: real_explore.launch.py = robot + EKF + X2 + SLAM Toolbox + Nav2 (one
# process) + frontier/TAD exploration. Keeps running after SSH closes. The rover WILL DRIVE by itself.
#   ./explore_start.sh                 Pi-only ROS graph
#   ./explore_start.sh --peer [ip]     also visible on the laptop over plain Wi-Fi (laptop_wifi_env.sh; rviz2)
#   ./explore_start.sh --mesh          over the BATMAN-adv MESH: discovery server ON THE PI (server_up.sh) +
#                                      explorer_relay (/mesh/map, /mesh/tf), as mapping_start.sh --mesh.
#                                      rover_supervisor.py uses it: laptop control with rover_teleop.py
#   MINUTES=5 ./explore_start.sh ...   stop by itself after 5 min (map saved as explore_<time>); 0 = never
#   BAG=1 ./explore_start.sh ...       also record /cmd_vel*, /esp32/drive (targets + PWM), /joint_states, /odom,
#                                      /wheel/odom, /imu, /rosout to logs/bag_<time> (drive diagnostics)
#   BAG=2 ./explore_start.sh ...       BAG=1 + /scan, /plan, local costmap + footprint (costmap_check.py; ~0.2 core)
# Rover STILL for ~15 s (ESP32 reset + gyro calibration), Nav2 comes up ~20 s after the start.
# STOP:  ~/rover_tests/explore_stop.sh [NAME]  (saves the map) | PAUSE: run drive_keys.sh (manual override)
# Killing everything is safe: esp32_bridge stops after 0.5 s without /cmd_vel, the ESP32 after 0.5 s without S.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs ~/maps
MODE=local
[ "$1" = "--peer" ] && export ROVER_PEER=${2:-10.189.50.26}
[ "$1" = "--mesh" ] && MODE=mesh
if [ $MODE != local ]; then              # discovery server first: env.sh reads its address
  source $HERE/server_up.sh; [ $SERVER_OK = 1 ] || exit 1
fi
echo $MODE > $HERE/logs/net_mode             # env.sh (explore_stop.sh) follows this mode
echo "$ROVER_PEER" > $HERE/logs/peer          # explore_stop.sh joins the same ROS graph
source $HERE/env.sh
LOG=$HERE/logs/explore_last.log; PG=$HERE/logs/explore.pgid
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/|nav2_container|lib/explorer_exploration/|lib/mesh_nodes/explorer_relay"
pgrep -f "$NODES" >/dev/null && { echo "already running (stop: ./explore_stop.sh):"; pgrep -af "$NODES" | cut -c1-100; exit 1; }
for p in "$ESP_PORT" "$LIDAR_PORT"; do [ -e "$p" ] || { echo "NOT FOUND: $p"; exit 1; }; done
ros2 pkg prefix explorer_exploration >/dev/null 2>&1 || { echo "explorer_exploration not built in ~/explorer_ws"; exit 1; }
ros2 daemon stop >/dev/null 2>&1; ros2 daemon start >/dev/null 2>&1 </dev/null
echo "under-voltage $(cat /sys/class/hwmon/hwmon1/in0_lcrit_alarm 2>/dev/null) | temp $(( $(cat /sys/class/hwmon/hwmon0/temp1_input) / 1000 )) C | clock $(date '+%F %T')"
echo "starting - keep the rover STILL"
# RESTART CHECK (2026-12-27): a stack killed < ~20 s ago (DDS lease) is still in the ROS graph, and the new
# launch can send its "load nodes" request to the DEAD nav2_container -> Nav2 empty, the rover just sits
# (seen 23 Dec and 27 Dec: restart after 11 s = 0 of 10 loaded, after 30 s = 10 of 10). So: wait until the
# old nodes have left the graph before every launch, and relaunch if the container did not load all 10.
graph_clear() {
  for i in $(seq 1 20); do
    ros2 node list --no-daemon --spin-time 2 2>/dev/null | grep -qE \
      "^/(nav2_container|slam_toolbox|bt_navigator|controller_server|lifecycle_manager_(navigation|slam))$" || return 0
    [ $i = 1 ] && echo "waiting for the old stack to leave the ROS graph ..."
  done
  echo "WARNING: old nodes still in the ROS graph after ~40 s"
}
stop_stack() { kill -TERM -- -$(cat $PG) 2>/dev/null; sleep 6; pkill -KILL -f "$NODES" 2>/dev/null; sleep 1; graph_clear; }
graph_clear
for b in 1 2 3; do
  ok=0
  for a in 1 2 3; do
    setsid nohup ros2 launch explorer_exploration real_explore.launch.py esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT \
        > $LOG 2>&1 < /dev/null &
    echo $! > $PG
    for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true: ESP32 running" $LOG && { ok=1; break; }; done
    [ $ok = 1 ] && break
    echo "attempt $a: ESP32 not ready in 20 s - restarting"
    stop_stack
  done
  [ $ok = 1 ] || { echo "GAVE UP: ESP32 never got ready"; exit 1; }
  for s in $(seq 1 45); do [ $(grep -c "Loaded node" $LOG) -ge 10 ] && break; sleep 1; done
  nl=$(grep -c "Loaded node" $LOG)
  [ $nl -ge 10 ] && break
  [ $b = 3 ] && { echo "GAVE UP: the Nav2 container loaded $nl of 10 nodes"; stop_stack; exit 1; }
  echo "launch $b: the Nav2 container loaded only $nl of 10 nodes - relaunching (rover still)"
  stop_stack
done
echo "Nav2 container: $nl of 10 nodes loaded"
# START TOLERANCE (2026-12-27, user): the first 2 goals with xy_goal_tolerance 0.15 m, then back to 0.4
# (start_tolerance.py; sets it before the first goal). START_TOL=0 skips it, START_TOL=0.2 another value.
rm -f $HERE/logs/start_tolerance.pid
if [ "${START_TOL:-0.15}" != 0 ]; then
  setsid nohup python3 -u $HERE/start_tolerance.py > $HERE/logs/start_tolerance.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/start_tolerance.pid
fi
grep -E "gyro bias|REJECTED|NOT calibrated" $LOG | sed 's/.*ESP32: //; s/.*\]: //' | tail -2
rm -f $HERE/logs/relay.pgid
if [ $MODE != local ]; then              # map + thinned TF for the laptop (mesh_nodes copy, unchanged)
  # ASYNCHRONOUS: publish() only queues the big map (SYNCHRONOUS default froze the sender at a weak link,
  # 2026-12-25); PYTHONFAULTHANDLER: the watchdog's SIGABRT prints where it was stuck
  # 2026-12-26, for the SENDER only (and its watchdog, which restarts it with its own environment):
  #   super_client_pi_mapfrag.xml = 1400-byte map pieces + 100 ms heartbeat (lost pieces are resent alone);
  #   MESH_MAP_COMPRESSION=z2 = packed maps (map_codec.py, ~20-40x smaller; receiver_one.py unpacks them).
  # Old behaviour: MESH_MAP_COMPRESSION=none MESH_SENDER_PROFILE=$HERE/super_client_pi.xml <this script> --mesh
  SENDER_VARS="MESH_MAP_COMPRESSION=${MESH_MAP_COMPRESSION:-z2} FASTRTPS_DEFAULT_PROFILES_FILE=${MESH_SENDER_PROFILE:-$HERE/super_client_pi_mapfrag.xml}"
  env $SENDER_VARS RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS PYTHONFAULTHANDLER=1 \
  setsid nohup ros2 launch mesh_nodes explorer_relay.launch.py > $HERE/logs/relay.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/relay.pgid
  # restarts the sender if it freezes (2026-12-25: it dropped out of DDS at a weak link and never came back)
  env $SENDER_VARS setsid nohup python3 -u $HERE/sender_watchdog.py >> $HERE/logs/sender_watchdog.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/sender_watchdog.pid
fi
echo "ESP32 ready; waiting for SLAM + Nav2 to activate ..."
n=0; for s in $(seq 1 150); do sleep 1; n=$(grep -c "Managed nodes are active" $LOG); [ $n -ge 2 ] && break; done   # 150 s: room for 2 STARTUP retries
if [ $n -ge 2 ]; then echo "SLAM + Nav2 active after $((s)) s"
else   # 2026-12-27: never explore with SLAM or Nav2 down (run A: SLAM's bond failed, Nav2 still sent a goal)
  echo "GAVE UP: SLAM/Nav2 not active after 150 s ($n of 2 managers) - stopping everything. Log: $LOG"
  grep -E "unable to be reached|Aborting bringup|STARTUP failed|manage_nodes not available" $LOG | sed 's/.*\]: //' | head -3
  $HERE/explore_stop.sh --nosave; exit 1
fi
if [ "${BAG:-0}" != 0 ]; then
  EXTRA=""; [ "$BAG" = 2 ] && EXTRA="/scan /plan /local_costmap/costmap /local_costmap/published_footprint"
  B=$HERE/logs/bag_$(date +%m%d_%H%M%S)
  setsid nohup ros2 bag record -o $B /cmd_vel /cmd_vel_nav /cmd_vel_smoothed /esp32/drive /joint_states /odom /wheel/odom /imu /rosout $EXTRA \
      > $HERE/logs/bag_record.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/bag.pid; echo "recording $B"
fi
if [ "${MINUTES:-0}" != 0 ]; then
  setsid nohup $HERE/explore_timer.sh $MINUTES explore_$(date +%m%d_%H%M%S) > $HERE/logs/explore_timer.log 2>&1 < /dev/null &
  sleep 1; cat $HERE/logs/explore_timer.log
fi
[ $MODE != local ] && { grep -q "TF 1 of every" $HERE/logs/relay.log && echo "explorer_relay: up ($(grep -o "map compression [a-z0-9]*" $HERE/logs/relay.log | tail -1), $SENDER_VARS)" || echo "explorer_relay: check $HERE/logs/relay.log"; }
echo "EXPLORING ($MODE). Watch: grep -E 'Sending goal|Reached|gave up|ERROR' $LOG | stop: ~/rover_tests/explore_stop.sh NAME"
