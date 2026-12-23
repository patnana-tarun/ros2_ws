#!/bin/bash
# ONE COMMAND: EXPLORATION + COMMUNICATION (2026-12-22), run on the LAPTOP. Mesh up on both sides first.
#   ./mission.sh start [MIN] [--laptop-at X,Y] [--view] [--force]
#     1 checks: Pi reachable over the mesh, Pi clock (< 5 ms, --force = go on anyway), rover supervisor idle
#     2 starts autonomous exploration for MIN minutes (default 6) on the Pi (supervisor -> explore_start.sh
#       --mesh: SLAM + Nav2 + explorer + explorer_relay). The rover is still ~15 s, then MOVES: keep clear.
#     3 waits for SLAM + explorer_relay, then starts the recording (mesh_collect.sh --bg: receiver + the Pi's
#       distance logger, 1 row/s each)
#     4 --view: mesh-only RViz (mesh_view.sh: map + TF + robot model from the mesh data) in the background
#     5 this terminal: LIVE COMMUNICATION MONITOR (comm_monitor.py): 1 line/s (level, Q, map age/gap/k,
#       map latency, on-time TF PDR, TF latency p95, TQ, distance) + a message whenever a warning starts or
#       ends: WATCH (early) -> WARNING -> DEPLOY (map age > 7 s = relay deployment backstop)
#   It ends BY ITSELF when the exploration timer stops the rover (the Pi saves the map as explore_<time>),
#   or Ctrl+C here = STOP NOW (rover stopped, map saved on the Pi as mission_<stamp>). Either way the
#   recording is then stopped and merged: data/mesh_results_pi_to_laptop/merged_<stamp>.csv/.xlsx/_score.txt
#   (+ v2 columns and the quality v2 score) and mission_<stamp>_events.log (every warning message).
#   ./mission.sh start --still ...   communication test only: SLAM mapping, NO exploration, the rover stays
#       still (unless driven with rover_teleop.py keys); ends with Ctrl+C (map saved as mission_<stamp>)
#   ./mission.sh start --attach [--view]   record + monitor a run that is ALREADY going (sends no start)
#   ./mission.sh stop      from another terminal: same as Ctrl+C
#   ./mission.sh status    rover status + recording state
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=~/ros2_ws/data/mesh_results_pi_to_laptop; mkdir -p $OUT/logs
STATE=$OUT/logs/collect.state
MPID=$OUT/logs/mission.pid
PI=fyp@192.168.123.2
source $HERE/laptop_mesh_env.sh >/dev/null

case "$1" in
start)
  [ -f $STATE ] && { echo "a recording is already running ($(cut -d' ' -f3- $STATE)): $HERE/mesh_collect.sh stop"; exit 1; }
  shift; MIN=6; LAP=0,0; VIEW=0; FORCE=""; STILL=0; ATTACH=0
  while [ -n "$1" ]; do case "$1" in --laptop-at) LAP=$2; shift;; --view) VIEW=1;; --force) FORCE=--force;; --still) STILL=1;; --attach) ATTACH=1;;
    [0-9]*) MIN=$1;; esac; shift; done
  # ---- 1 checks (before anything moves)
  ping -c1 -W2 192.168.123.2 >/dev/null || { echo "Pi 192.168.123.2 not reachable over the mesh (start the mesh on both)"; exit 1; }
  OFF=$(ssh -o ConnectTimeout=8 $PI "chronyc tracking | awk '/System time/ {print (\$6==\"slow\" ? -\$4 : \$4)}'" < /dev/null)
  echo "Pi clock offset: ${OFF:-?} s"
  python3 -c "import sys; sys.exit(0 if abs(float('${OFF:-9}')) < 0.005 else 1)" 2>/dev/null || {
    [ -n "$FORCE" ] && echo "WARNING: clock offset >= 5 ms, latency values will be off (--force)" \
    || { echo "Pi clock NOT synced (< 5 ms needed). On the Pi: sudo systemctl restart chronyd; sudo chronyc makestep"; exit 1; }; }
  PISTART=$(ssh $PI 'date +%s' < /dev/null)
  if [ $ATTACH = 1 ]; then echo ">>> attaching to the run already going on the rover (no start command sent)"; else
  ST=$(timeout 25 python3 $HERE/rover_teleop.py status 2>&1)
  echo "$ST" | sed -n 1,2p
  echo "$ST" | grep -q "state: IDLE" || { echo "rover is not IDLE (or no status): not starting. Stop it first: $HERE/rover_teleop.py stop-nosave"; exit 1; }
  # ---- 2 exploration
  if [ $STILL = 1 ]; then
    echo ">>> starting SLAM mapping only (no exploration): the rover stays still"
    A=$(timeout 30 python3 $HERE/rover_teleop.py mapping | tail -1); echo "$A"; echo "$A" | grep -q "^OK" || { echo "mapping was not accepted: nothing started"; exit 1; }
  else
    echo ">>> starting exploration, $MIN min. Rover still ~15 s, then it MOVES."
    A=$(timeout 30 python3 $HERE/rover_teleop.py explore $MIN | tail -1); echo "$A"; echo "$A" | grep -q "^OK" || { echo "explore was not accepted: nothing started"; exit 1; }
  fi
  fi
  # ---- 3 wait for SLAM + relay, then record
  # ready = SLAM + Nav2 ACTIVE (explore: the timer is armed only then; still: SLAM's map is published) +
  # relay running; recording before that shows a false DEPLOY (no map sent yet)
  echo "waiting for SLAM + Nav2 to be active on the rover ..."
  RDY=0
  for i in $(seq 1 120); do
    if [ $STILL = 1 ]; then C='pgrep -f ^/opt/ros/jazzy/lib/slam_toolbox/ >/dev/null'   # mapping: no Nav2
    else C="[ \$(stat -c %Y ~/rover_tests/logs/explore_timer.log 2>/dev/null || echo 0) -ge $PISTART ] && grep -q armed ~/rover_tests/logs/explore_timer.log"; fi
    ssh $PI "$C && pgrep -f '^/usr/bin/python3 .*lib/mesh_nodes/explorer_relay' >/dev/null" < /dev/null && { RDY=1; break; }
    ssh $PI "pgrep -f '^/bin/bash ./explore_start.sh' >/dev/null || pgrep -f ^/opt/ros/jazzy/lib/slam_toolbox/ >/dev/null" < /dev/null || { echo "the rover stack stopped during start-up: $(ssh $PI 'tail -2 ~/rover_tests/logs/supervisor_action.log' < /dev/null)"; exit 1; }
    sleep 2
  done
  [ $RDY = 1 ] && echo "rover ready: SLAM + Nav2 active, relay up" || echo "WARNING: rover not ready after 4 min, recording anyway"
  sleep 4                                  # first map over the mesh
  $HERE/mesh_collect.sh start --bg --laptop-at $LAP $FORCE || { echo "recording did not start: stopping the rover"; timeout 30 python3 $HERE/rover_teleop.py stop mission_fail_$(date +%m%d_%H%M%S); exit 1; }
  read STAMP _ < $STATE
  EV=$OUT/mission_${STAMP}_events.log
  echo "$(date +%T)  mission $STAMP: $([ $STILL = 1 ] && echo 'still (mapping only)' || echo "explore $MIN min"), laptop at $LAP" > $EV
  echo $$ > $MPID
  # ---- 4 optional RViz
  VPID=""
  if [ $VIEW = 1 ] && ! pgrep -f "__node:=rviz_mesh" >/dev/null; then
    setsid nohup $HERE/mesh_view.sh > $OUT/logs/mission_view.log 2>&1 < /dev/null & VPID=$!
  fi
  rm -f $OUT/logs/mission.ended
  # ---- end watcher: the exploration timer fired, or SLAM is gone -> end the monitor (SIGINT = clean end)
  ( sleep 20
    while [ -f $STATE ]; do
      ssh -o ConnectTimeout=5 $PI "{ [ $STILL = 0 ] && [ \$(stat -c %Y ~/rover_tests/logs/explore_timer.log 2>/dev/null || echo 0) -ge $PISTART ] && grep -q firing ~/rover_tests/logs/explore_timer.log; } || ! pgrep -f ^/opt/ros/jazzy/lib/slam_toolbox/ >/dev/null" < /dev/null \
        && { echo "$(date +%T)  exploration ended on the rover (timer / stack stopped)" | tee -a $EV; touch $OUT/logs/mission.ended
             pkill -INT -f "comm_monitor.py $OUT/tf_blackbox_hops.log"; break; }
      sleep 5
    done ) &
  WPID=$!
  # ---- 5 live monitor (foreground)
  trap 'true' INT
  python3 -u $HERE/comm_monitor.py $OUT/tf_blackbox_hops.log rover_tests/logs/distance_$STAMP.csv $STATE $EV
  trap - INT
  kill $WPID 2>/dev/null
  if [ ! -f $OUT/logs/mission.ended ]; then
    echo "$(date +%T)  STOP requested: rover stop + map save mission_$STAMP" | tee -a $EV
    timeout 40 python3 $HERE/rover_teleop.py stop mission_$STAMP
  fi
  [ -f $STATE ] && $HERE/mesh_collect.sh stop
  [ -n "$VPID" ] && echo "RViz (mesh view) keeps running; close its window when done."
  rm -f $MPID $OUT/logs/mission.ended
  echo "mission $STAMP done: $OUT/merged_$STAMP.csv  (score: merged_${STAMP}_score.txt, warnings: $(basename $EV))" ;;
stop)
  [ -f $MPID ] || { echo "no mission running"; exit 1; }
  pkill -INT -f "comm_monitor.py $OUT/tf_blackbox_hops.log" && echo "stop sent to the mission terminal" ;;
status)
  timeout 25 python3 $HERE/rover_teleop.py status
  [ -f $STATE ] && echo "recording since $(cut -d' ' -f3- $STATE)" || echo "not recording" ;;
*) sed -n 2,20p "$0" ;;
esac
