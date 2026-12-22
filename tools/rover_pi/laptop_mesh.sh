#!/bin/bash
# LAPTOP side of the BATMAN-adv mesh (rover Pi 192.168.123.2 -> laptop 192.168.123.1). Runs on the LAPTOP only.
# The Fast DDS discovery server runs ON THE PI (192.168.123.2:11811, started by mesh_drive.sh / mapping_start.sh --mesh).
#   ./laptop_mesh.sh start [one|st|mt]   receiver, idle until a recording starts:
#                               one = receiver_one.py (DEFAULT since 2026-12-22): st + raw logger + /base/map, /base/tf
#                                     for RViz in ONE process = one copy of /mesh/* over the mesh
#                               st = tf_rolling_metrics_st_node (single-threaded, recommended: true latency)
#                               mt = original tf_rolling_metrics_node (multi-threaded, unchanged)
#                               + raw_mesh_event_logger. Code: ~/mesh_rx_ws (Pi's receiver + the st files)
#   ./laptop_mesh.sh cmd WORD   send start / stop / exit to the receiver (mesh_collect.sh does this for you)
#   ./laptop_mesh.sh status     mesh neighbours, Pi, receiver, CSV rows
#   ./laptop_mesh.sh stop       stop the receiver
# Recording with distance: ./mesh_collect.sh start | stop.  RViz: source laptop_mesh_env.sh; rviz2
# Results: ~/ros2_ws/data/mesh_results_pi_to_laptop/ (settings: ~/mesh_rx_ws/receiver_pi_to_laptop.yaml)
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=~/ros2_ws/data/mesh_results_pi_to_laptop; mkdir -p $OUT/logs
PARAMS=~/mesh_rx_ws/receiver_pi_to_laptop.yaml
PROFILE=$HOME/ros2_ws/tools/rover_pi/super_client_pi.xml
mesh_env() {
  export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_DOMAIN_ID=34 ROS_LOCALHOST_ONLY=0
  export ROS_DISCOVERY_SERVER=192.168.123.2:11811 FASTRTPS_DEFAULT_PROFILES_FILE=$PROFILE
  unset ROS_AUTOMATIC_DISCOVERY_RANGE ROS_STATIC_PEERS
}
rx_up() { pgrep -f "__node:=tf_rolling_metrics_node" >/dev/null; }   # the receiver (st or mt) by its node name
case "$1" in
start)
  ip -4 addr show bat0 2>/dev/null | grep -q 192.168.123.1 || { echo "NO MESH on the laptop: run  sudo ~/demo_com/start-mesh.sh"; exit 1; }
  VAR=${2:-one}; LAUNCH=receiver.launch.py; [ "$VAR" = st ] && LAUNCH=receiver_st.launch.py
  if rx_up; then echo "receiver: already running ($(pgrep -af receiver_one.py >/dev/null && echo one || (pgrep -af tf_rolling_metrics_st_node >/dev/null && echo st || echo mt))); stop it first to switch)"; else
    ( unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH
      source /opt/ros/jazzy/setup.bash; source ~/mesh_rx_ws/install/setup.bash; mesh_env
      if [ "$VAR" = one ]; then   # one process = one copy of /mesh/* over the mesh (receiver_one.py)
        setsid nohup python3 -u $HERE/receiver_one.py --ros-args --params-file $PARAMS \
          -p explorer_mac:=2c:cf:67:34:1d:9c -r tf_rolling_metrics_node:__node:=tf_rolling_metrics_node \
          > $OUT/logs/receiver_${VAR}_$(date +%m%d_%H%M%S).log 2>&1 < /dev/null &
      else
      setsid nohup ros2 launch mesh_nodes $LAUNCH params_file:=$PARAMS \
          explorer_mac:=2c:cf:67:34:1d:9c > $OUT/logs/receiver_${VAR}_$(date +%m%d_%H%M%S).log 2>&1 < /dev/null &
      fi
      echo $! > $OUT/logs/receiver.pgid )
    sleep 4; rx_up && echo "receiver ($VAR): started (raw logger records every /mesh message; metrics rows only while recording)" \
      || { echo "receiver FAILED: see $OUT/logs/"; exit 1; }
  fi ;;
cmd)
  ( source /opt/ros/jazzy/setup.bash; mesh_env
    timeout 20 ros2 topic pub --once -w 1 --keep-alive 3 /mesh/logger_cmd std_msgs/msg/String "{data: $2}" >/dev/null 2>&1 ) \
    && echo "receiver: '$2' sent" || { echo "receiver: could not send '$2' (receiver or the Pi's discovery server not up?)"; exit 1; } ;;
status)
  ip -4 -br addr show bat0 2>/dev/null || echo "bat0: DOWN"
  sudo -n batctl o 2>/dev/null | tail -n +3 || echo "(batctl needs the sudoers rule)"
  ping -c1 -W2 192.168.123.2 >/dev/null && echo "Pi 192.168.123.2: reachable" || echo "Pi 192.168.123.2: NOT reachable"
  rx_up && echo "receiver: running ($(pgrep -af tf_rolling_metrics_st_node >/dev/null && echo st single-threaded || echo mt multi-threaded))" || echo "receiver: not running"
  for f in $OUT/*.csv; do [ -f "$f" ] && echo "$(basename $f): $(($(wc -l < $f) - 1)) rows, last $(stat -c %y $f | cut -c12-19)"; done ;;
stop)
  [ -f $OUT/logs/receiver.pgid ] && kill -TERM -- -$(cat $OUT/logs/receiver.pgid) 2>/dev/null
  sleep 2; pkill -f "__node:=tf_rolling_metrics_node|lib/mesh_nodes/raw_mesh_event_logger" 2>/dev/null
  for i in $(seq 1 20); do rx_up || break; sleep 0.5; done           # wait until it is really gone
  rx_up && { pkill -KILL -f "__node:=tf_rolling_metrics_node|lib/mesh_nodes/raw_mesh_event_logger" 2>/dev/null; sleep 1; }
  rm -f $OUT/logs/receiver.pgid; echo "receiver stopped (mesh itself: sudo ~/demo_com/stop-mesh.sh)" ;;
*) sed -n 2,10p "$0" ;;
esac
