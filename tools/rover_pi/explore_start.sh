#!/bin/bash
# AUTONOMOUS EXPLORATION on the Pi: real_explore.launch.py = robot + EKF + X2 + SLAM Toolbox + Nav2 (one
# process) + frontier/TAD exploration. Keeps running after SSH closes. The rover WILL DRIVE by itself.
#   ./explore_start.sh                 Pi-only ROS graph
#   ./explore_start.sh --peer [ip]     also visible on the laptop over plain Wi-Fi (laptop_wifi_env.sh; rviz2)
#   ./explore_start.sh --mesh          over the BATMAN-adv MESH (both sides: sudo ~/demo_com/start-mesh.sh):
#                                      discovery server ON THE PI + explorer_relay (/mesh/map, /mesh/tf) as in
#                                      mapping_start.sh --mesh -> laptop: mesh_collect.sh start --st records with the
#                                      comm score; take over any time: ssh -t fyp@192.168.123.2 ~/rover_tests/takeover.sh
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
echo $MODE > $HERE/logs/net_mode             # env.sh (takeover.sh, explore_stop.sh) follows this mode
echo "$ROVER_PEER" > $HERE/logs/peer          # explore_stop.sh joins the same ROS graph
source $HERE/env.sh
LOG=$HERE/logs/explore_last.log; PG=$HERE/logs/explore.pgid
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/|nav2_container|lib/explorer_exploration/|lib/mesh_nodes/explorer_relay"
pgrep -f "$NODES" >/dev/null && { echo "already running (stop: ./explore_stop.sh):"; pgrep -af "$NODES" | cut -c1-100; exit 1; }
for p in "$ESP_PORT" "$LIDAR_PORT"; do [ -e "$p" ] || { echo "NOT FOUND: $p"; exit 1; }; done
ros2 pkg prefix explorer_exploration >/dev/null 2>&1 || { echo "explorer_exploration not built in ~/explorer_ws"; exit 1; }
if [ $MODE = mesh ]; then
  ip -4 addr show bat0 2>/dev/null | grep -q 192.168.123.2 || { echo "NO MESH: bat0 has no 192.168.123.2 (run ~/demo_com/start-mesh.sh)"; exit 1; }
  ping -c2 -W2 192.168.123.1 >/dev/null && echo "mesh: laptop 192.168.123.1 reachable" \
    || echo "mesh: WARNING laptop 192.168.123.1 not reachable (rover runs anyway; laptop can join later)"
  echo "clock: $(chronyc tracking 2>/dev/null | grep -E 'System time' | sed 's/ *: */ /')"
  if ss -uln | grep -qE ":11811\b"; then echo "discovery server: already running"; else
    setsid nohup fastdds discovery -i 0 -l 192.168.123.2 -p 11811 > $HERE/logs/discovery_server.log 2>&1 < /dev/null &
    sleep 2; ss -uln | grep -qE ":11811\b" && echo "discovery server: started on $ROS_DISCOVERY_SERVER" \
      || { echo "discovery server FAILED: $HERE/logs/discovery_server.log"; exit 1; }
  fi
fi
ros2 daemon stop >/dev/null 2>&1; ros2 daemon start >/dev/null 2>&1 </dev/null
echo "under-voltage $(cat /sys/class/hwmon/hwmon1/in0_lcrit_alarm 2>/dev/null) | temp $(( $(cat /sys/class/hwmon/hwmon0/temp1_input) / 1000 )) C | clock $(date '+%F %T')"
echo "starting - keep the rover STILL"
ok=0
for a in 1 2 3; do
  setsid nohup ros2 launch explorer_exploration real_explore.launch.py esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT \
      > $LOG 2>&1 < /dev/null &
  echo $! > $PG
  for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true: ESP32 running" $LOG && { ok=1; break; }; done
  [ $ok = 1 ] && break
  echo "attempt $a: ESP32 not ready in 20 s - restarting"
  kill -TERM -- -$(cat $PG) 2>/dev/null; sleep 6; pkill -KILL -f "$NODES" 2>/dev/null; sleep 1
done
[ $ok = 1 ] || { echo "GAVE UP: ESP32 never got ready"; exit 1; }
grep -E "gyro bias|REJECTED|NOT calibrated" $LOG | sed 's/.*ESP32: //; s/.*\]: //' | tail -2
rm -f $HERE/logs/relay.pgid
if [ $MODE = mesh ]; then                # sender side of the mesh measurements (mesh_nodes copy, unchanged)
  setsid nohup ros2 launch mesh_nodes explorer_relay.launch.py > $HERE/logs/relay.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/relay.pgid
fi
echo "ESP32 ready; waiting for SLAM + Nav2 to activate ..."
n=0; for s in $(seq 1 90); do sleep 1; n=$(grep -c "Managed nodes are active" $LOG); [ $n -ge 2 ] && break; done
[ $n -ge 2 ] && echo "SLAM + Nav2 active after $((s)) s" || echo "WARNING: Nav2/SLAM not active after 90 s ($n of 2 managers): check $LOG"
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
[ $MODE = mesh ] && { grep -q "TF 1 of every" $HERE/logs/relay.log && echo "explorer_relay: up" || echo "explorer_relay: check $HERE/logs/relay.log"; }
echo "EXPLORING ($MODE). Watch: grep -E 'Sending goal|Reached|gave up|ERROR' $LOG | stop: ~/rover_tests/explore_stop.sh NAME"
