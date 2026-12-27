#!/bin/bash
# VIRTUAL ROVER (2026-12-27), ON THE PI: the full real autonomy stack (real_explore.launch.py: same code,
# parameters and behaviour tree as explore_start.sh) driving fake_robot (a simulated ESP32 + X2 in a
# 9 x 6 m room with a doorway, a box and a pillar) instead of the hardware. The real ESP32 port is never
# opened, so the WHEELS CANNOT MOVE. Tests exploration, Nav2, SLAM and the laptop RViz with the rover still.
#   ./virtual_explore.sh start [--mesh]   --mesh: + discovery server, explorer_relay (map/TF) and
#                                          viz_relay.py (path, frontiers, goal) for mesh_view.sh on the laptop
#   ./virtual_explore.sh status           goals / reached / gave up / errors so far
#   ./virtual_explore.sh stop             stops ONLY what this script started (saved process groups)
# fake_robot's IMU chip faces DOWN (old layout) -> imu_up:=false, as hw_selftest does; its track = robot.yaml 0.50.
# Not tested here (fake_robot is ideal): weak turns, the < 0.2 m/s limit, encoder FAULTs, X2 empty bins.
HERE=$(cd "$(dirname "$0")" && pwd); L=$HERE/logs; mkdir -p $L
V=$L/virtual; mkdir -p $V
LOG=$V/explore.log
case "$1" in
start)
  for f in $V/*.pgid; do [ -f "$f" ] && kill -0 -- -$(cat $f) 2>/dev/null && { echo "already running ($f): ./virtual_explore.sh stop"; exit 1; }; done
  NODES="lib/explorer_bringup/esp32_bridge|nav2_container|lib/slam_toolbox/|lib/explorer_exploration/"
  pgrep -f "$NODES" >/dev/null && { echo "a rover stack is running: stop it first"; pgrep -af "$NODES" | cut -c1-100; exit 1; }
  rm -f $V/*.pgid
  if [ "$2" = "--mesh" ]; then source $HERE/server_up.sh; [ $SERVER_OK = 1 ] || exit 1; export ROVER_NET=mesh
  else export ROVER_NET=local; fi
  source $HERE/env.sh
  setsid nohup ros2 run explorer_bringup fake_robot --track 0.50 > $V/fake_robot.log 2>&1 < /dev/null &
  echo $! > $V/fake.pgid; sleep 2
  setsid nohup ros2 launch explorer_exploration real_explore.launch.py \
      esp_port:=socket://localhost:47001 lidar_port:=socket://localhost:47002 imu_up:=false > $LOG 2>&1 < /dev/null &
  echo $! > $V/stack.pgid
  [ "${START_TOL:-0.15}" != 0 ] && { setsid nohup python3 -u $HERE/start_tolerance.py > $V/start_tolerance.log 2>&1 < /dev/null &
                                    echo $! > $V/tol.pgid; }
  if [ $ROVER_NET = mesh ]; then
    SENDER_VARS="MESH_MAP_COMPRESSION=${MESH_MAP_COMPRESSION:-z2} FASTRTPS_DEFAULT_PROFILES_FILE=$HERE/super_client_pi_mapfrag.xml"
    env $SENDER_VARS RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS \
      setsid nohup ros2 launch mesh_nodes explorer_relay.launch.py > $V/relay.log 2>&1 < /dev/null &
    echo $! > $V/relay.pgid
    setsid nohup python3 -u $HERE/viz_relay.py > $V/viz_relay.log 2>&1 < /dev/null &
    echo $! > $V/viz.pgid
  fi
  echo "virtual rover starting ($ROVER_NET); waiting for SLAM + Nav2 ..."
  n=0; for s in $(seq 1 90); do sleep 1; n=$(grep -c "Managed nodes are active" $LOG); [ $n -ge 2 ] && break; done
  [ $n -ge 2 ] && echo "SLAM + Nav2 active after $s s. EXPLORING the virtual room. Log: $LOG" \
               || echo "WARNING: $n of 2 managers active after 90 s: check $LOG"
  ;;
status)
  echo "goals $(grep -c 'Sending goal' $LOG) | reached $(grep -c 'Reached the goal' $LOG) | gave up $(grep -c 'gave up' $LOG)" \
       "| errors $(grep -c '\[ERROR\]' $LOG) | complete $(grep -ci 'exploration complete' $LOG)"
  grep -E "Sending goal|Reached|gave up|ERROR|omplete" $LOG | tail -5 | cut -c1-160
  ;;
stop)
  for k in tol viz relay stack fake; do
    f=$V/$k.pgid; [ -f $f ] || continue
    kill -INT -- -$(cat $f) 2>/dev/null
  done
  sleep 8
  for k in tol viz relay stack fake; do
    f=$V/$k.pgid; [ -f $f ] || continue
    kill -0 -- -$(cat $f) 2>/dev/null && { echo "$k still alive -> KILL"; kill -KILL -- -$(cat $f) 2>/dev/null; }
    rm -f $f
  done
  echo "virtual rover stopped (discovery server left running)"
  ;;
*) sed -n 2,10p "$0" ;;
esac
