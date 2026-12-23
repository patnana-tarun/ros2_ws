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
start_stack() {   # launch + wait for the ESP32 (3 tries); returns 1 if the ESP32 never got ready
  ok=0
  for a in 1 2 3; do
    setsid nohup ros2 launch explorer_exploration real_explore.launch.py esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT \
        > $LOG 2>&1 < /dev/null &
    echo $! > $PG
    for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true: ESP32 running" $LOG && { ok=1; break; }; done
    [ $ok = 1 ] && return 0
    echo "attempt $a: ESP32 not ready in 20 s - restarting"
    stop_stack
  done
  return 1
}
stop_stack() {    # 15 s (was 6): the discovery server must drop the dead participants first, or the next
                  # launch can send its "load nodes" request to the dead nav2_container (seen 2026-12-23)
  kill -TERM -- -$(cat $PG) 2>/dev/null; sleep 6; pkill -KILL -f "$NODES" 2>/dev/null; sleep 9
}
for b in 1 2 3; do
  start_stack || { echo "GAVE UP: ESP32 never got ready"; exit 1; }
  # Nav2 container must have loaded its nodes (normally within seconds of the launch)
  for s in $(seq 1 45); do grep -q "Loaded node" $LOG && break; sleep 1; done
  grep -q "Loaded node" $LOG && break
  [ $b = 3 ] && { echo "GAVE UP: the Nav2 container never loaded its nodes"; stop_stack; exit 1; }
  echo "launch $b: Nav2 container EMPTY (no node loaded in 45 s) - relaunching the stack (rover still)"
  stop_stack
done
grep -E "gyro bias|REJECTED|NOT calibrated" $LOG | sed 's/.*ESP32: //; s/.*\]: //' | tail -2
rm -f $HERE/logs/relay.pgid
if [ $MODE != local ]; then              # map + thinned TF for the laptop (mesh_nodes copy, unchanged)
  setsid nohup ros2 launch mesh_nodes explorer_relay.launch.py > $HERE/logs/relay.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/relay.pgid
  # planned path + frontiers for the laptop RViz (viz_relay.py: sends only while RViz subscribes)
  setsid nohup python3 -u $HERE/viz_relay.py > $HERE/logs/viz_relay.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/viz_relay.pid
  # relay-deployment HOLD (deploy_hold.py): the laptop's DEPLOY procedure / a lost link pause the explorer
  setsid nohup python3 -u $HERE/deploy_hold.py >> $HERE/logs/deploy_hold.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/deploy_hold.pid
fi
echo "ESP32 ready; waiting for SLAM + Nav2 to activate ..."
n=0; for s in $(seq 1 90); do sleep 1; n=$(grep -c "Managed nodes are active" $LOG); [ $n -ge 2 ] && break
  grep -qE "no reply within 60 s|Aborting bringup|STARTUP failed" $LOG && break; done   # lost reply: repair now
if [ $n -ge 2 ]; then echo "SLAM + Nav2 active after $((s)) s"
else   # START-UP CHECK (2026-12-22): never leave a run where SLAM/Nav2 are down (the rover would just sit)
  echo "SLAM/Nav2 NOT active after $s s ($n of 2 managers): repairing the start-up (nav_ready.sh)"
  if ! $HERE/nav_ready.sh $LOG 2>&1 | tee -a $HERE/logs/nav_ready.log | tail -1 | grep -q READY; then
    echo "GAVE UP: SLAM/Nav2 never became active - stopping everything (nothing saved). Log: logs/nav_ready.log"
    $HERE/explore_stop.sh --nosave; exit 1
  fi
  echo "SLAM + Nav2 active after the repair"
fi
# START-UP MOVE (2026-12-23): explorer paused, Nav2 drives straight START_MOVE m forward (backward if the front
# is blocked; collision-checked, NO spin), explorer released -> SLAM gets new scans every 0.2 m, so the first
# frontier is never a ring centred on the still rover. START_MOVE=0 skips it.
if [ "${START_MOVE:-0.6}" != 0 ]; then
  echo "start-up move: ${START_MOVE:-0.6} m straight (the rover MOVES now)"
  timeout 60 python3 -u $HERE/start_move.py ${START_MOVE:-0.6} 2>&1 | grep "start_move:" | tee -a $HERE/logs/start_move.log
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
[ $MODE != local ] && { grep -q "TF 1 of every" $HERE/logs/relay.log && echo "explorer_relay: up" || echo "explorer_relay: check $HERE/logs/relay.log"; }
echo "EXPLORING ($MODE). Watch: grep -E 'Sending goal|Reached|gave up|ERROR' $LOG | stop: ~/rover_tests/explore_stop.sh NAME"
