#!/bin/bash
# Start SLAM mapping on the Pi and leave it running (survives the SSH session):
# mapping.launch.py (robot + EKF + X2 + SLAM Toolbox) with retry, then map_live.py (picture for the laptop).
# Rover STILL for ~15 s (ESP32 reset + gyro calibration; the X2 starts after it).
#   (no option)       Pi-only ROS graph
#   --peer [ip]       also visible on the laptop over plain Wi-Fi (laptop: source laptop_wifi_env.sh; rviz2)
#   --mesh            over the BATMAN-adv MESH (both sides: sudo ~/demo_com/start-mesh.sh, laptop first):
#                     starts the Fast DDS discovery server ON THE PI (192.168.123.2:11811), SLAM, and
#                     explorer_relay (/mesh/map, /mesh/tf + status for the laptop's receiver). Every topic
#                     is reachable from the laptop (laptop_mesh_env.sh). One-command version: mesh_drive.sh
# Then drive:  ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh     Save + stop:  ~/rover_tests/mapping_stop.sh NAME
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs ~/maps
MODE=local
[ "$1" = "--peer" ] && export ROVER_PEER=${2:-10.69.97.26}    # publish to the laptop over Wi-Fi
[ "$1" = "--mesh" ] && MODE=mesh
if [ $MODE != local ]; then              # discovery server first: env.sh reads its address
  source $HERE/server_up.sh; [ $SERVER_OK = 1 ] || exit 1
fi
echo $MODE > $HERE/logs/net_mode          # env.sh (and drive_keys / mapping_stop) follow this mode
source $HERE/env.sh
LOG=$HERE/logs/mapping_last.log; PG=$HERE/logs/mapping.pgid
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/|lib/mesh_nodes/explorer_relay"
pgrep -f "$NODES" >/dev/null && { echo "already running (stop: ./mapping_stop.sh):"; pgrep -af "$NODES" | cut -c1-100; exit 1; }
for p in "$ESP_PORT" "$LIDAR_PORT"; do [ -e "$p" ] || { echo "NOT FOUND: $p"; exit 1; }; done
if [ $MODE = mesh ]; then
  ping -c2 -W2 192.168.123.1 >/dev/null && echo "mesh: laptop 192.168.123.1 reachable" \
    || echo "mesh: WARNING laptop 192.168.123.1 not reachable (rover runs anyway; laptop can join later)"
  echo "clock: $(chronyc tracking 2>/dev/null | grep -E 'System time' | sed 's/ *: */ /')"
fi
ros2 daemon stop >/dev/null 2>&1; ros2 daemon start >/dev/null 2>&1 </dev/null
echo "under-voltage $(cat /sys/class/hwmon/hwmon1/in0_lcrit_alarm) | temp $(( $(cat /sys/class/hwmon/hwmon0/temp1_input) / 1000 )) C"
echo "starting - keep the rover STILL"
ok=0
for a in 1 2 3; do
  setsid nohup ros2 launch explorer_bringup mapping.launch.py esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT \
      > $LOG 2>&1 < /dev/null &
  echo $! > $PG
  for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true: ESP32 running" $LOG && { ok=1; break; }; done
  [ $ok = 1 ] && break
  echo "attempt $a: ESP32 not ready in 20 s - restarting"
  kill -TERM -- -$(cat $PG) 2>/dev/null; sleep 6; pkill -KILL -f "$NODES" 2>/dev/null; sleep 1
done
[ $ok = 1 ] || { echo "GAVE UP: ESP32 never got ready"; exit 1; }
rm -f $HERE/logs/map_live.pid $HERE/logs/relay.pgid
if [ $MODE != local ]; then              # sender side of the mesh measurements (mesh_nodes copy, unchanged)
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
elif [ -z "$ROVER_PEER" ]; then          # map picture for watch_map.sh (~35 % CPU); not needed with laptop RViz
  setsid nohup python3 $HERE/map_live.py > $HERE/logs/map_live.log 2>&1 < /dev/null &
  echo $! > $HERE/logs/map_live.pid
fi
sleep 6
grep -E "gyro bias|REJECTED|NOT calibrated" $LOG | sed 's/.*ESP32: //; s/.*\]: //'
grep -q "slam_toolbox.*\(Configuring\|Activating\)\|Registering sensor" $LOG && echo "SLAM Toolbox: up" || echo "SLAM Toolbox: check $LOG"
[ $MODE != local ] && { grep -q "TF 1 of every" $HERE/logs/relay.log && echo "explorer_relay: up ($(grep -o "map compression [a-z0-9]*" $HERE/logs/relay.log | tail -1), $SENDER_VARS)" || echo "explorer_relay: check $HERE/logs/relay.log"; }
echo "MAPPING RUNNING ($MODE). Drive: ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh | save+stop: ~/rover_tests/mapping_stop.sh NAME"
