#!/bin/bash
# ONE COMMAND: EXPLORATION + COMMUNICATION (2026-12-22), run on the LAPTOP. Mesh up on both sides first.
#   ./mission.sh start [MIN] [--laptop-at X,Y] [--view] [--force]
#     1 checks: Pi reachable over the mesh, Pi clock (< 5 ms, --force = go on anyway), rover supervisor idle
#     2 (order since 2026-12-23: recording + RViz FIRST, then the start command) starts autonomous exploration for MIN minutes (default 6) on the Pi (supervisor -> explore_start.sh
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
SSH="ssh -o ConnectTimeout=8 -o ServerAliveInterval=3 -o ServerAliveCountMax=3"   # never hang on a lost link
source $HERE/laptop_mesh_env.sh >/dev/null
close_view() {   # the mesh RViz + its laptop robot_state_publisher (mesh_view.sh cleans up on TERM)
  pkill -TERM -f "^/bin/bash $HERE/mesh_view.sh" 2>/dev/null
  pkill -TERM -f "__node:=rviz_mesh" 2>/dev/null
  pkill -TERM -f "__node:=base_robot_state_publisher" 2>/dev/null
  for i in $(seq 1 10); do pgrep -f "__node:=rviz_mesh|__node:=base_robot_state_publisher" >/dev/null || break; sleep 0.5; done
  pkill -KILL -f "__node:=rviz_mesh|__node:=base_robot_state_publisher" 2>/dev/null; true
}
leftovers() {    # everything a mission may start, laptop + Pi; prints what is still running
  pgrep -af "__node:=rviz_mesh|__node:=base_robot_state_publisher|comm_monitor.py|__node:=tf_rolling_metrics_node|^ssh .*tail -n [+0-9]* -F rover_tests" | grep -v pgrep
  # anchored patterns: an unanchored one would match this ssh command's own shell on the Pi
  $SSH $PI 'pgrep -af "^python3 (-u )?[^ ]*(distance_logger|viz_relay|start_move|deploy_hold)\.py|^/usr/bin/python3 [^ ]*/(explorer_bringup|explorer_exploration|mesh_nodes)/|^/opt/ros/jazzy/lib/(slam_toolbox|rclcpp_components|robot_localization|robot_state_publisher)/"' < /dev/null
}

case "$1" in
start)
  [ -f $STATE ] && { echo "a recording is already running ($(cut -d' ' -f3- $STATE)): $HERE/mesh_collect.sh stop"; exit 1; }
  shift; MIN=6; LAP=0,0; VIEW=0; FORCE=""; STILL=0; ATTACH=0
  while [ -n "$1" ]; do case "$1" in --laptop-at) LAP=$2; shift;; --view) VIEW=1;; --force) FORCE=--force;; --still) STILL=1;; --attach) ATTACH=1;;
    [0-9]*) MIN=$1;; esac; shift; done
  # ---- 1 checks (before anything moves)
  ping -c1 -W2 192.168.123.2 >/dev/null || { echo "Pi 192.168.123.2 not reachable over the mesh (start the mesh on both)"; exit 1; }
  OFF=$($SSH $PI "chronyc tracking | awk '/System time/ {print (\$6==\"slow\" ? -\$4 : \$4)}'" < /dev/null)
  echo "Pi clock offset: ${OFF:-?} s"
  python3 -c "import sys; sys.exit(0 if abs(float('${OFF:-9}')) < 0.005 else 1)" 2>/dev/null || {
    [ -n "$FORCE" ] && echo "WARNING: clock offset >= 5 ms, latency values will be off (--force)" \
    || { echo "Pi clock NOT synced (< 5 ms needed). On the Pi: sudo systemctl restart chronyd; sudo chronyc makestep"; exit 1; }; }
  PISTART=$($SSH $PI 'date +%s' < /dev/null)
  if [ $ATTACH = 0 ]; then
    ST=$(timeout 25 python3 $HERE/rover_teleop.py status 2>&1)
    echo "$ST" | sed -n 1,2p
    echo "$ST" | grep -q "state: IDLE" || { echo "rover is not IDLE (or no status): not starting. Stop it first: $HERE/rover_teleop.py stop-nosave"; exit 1; }
  fi
  # ---- 2 recording FIRST (2026-12-23): receiver + Pi distance logger + start command all need the mesh, so
  # they run while the rover is still next to the laptop. (Started after the rover was ready, the 11:40 run
  # had already driven out of range: no recording, and RViz never opened.) The monitor shows OFF until the
  # rover stack sends; DEPLOY needs a first map, so there is no false alarm at the start.
  $HERE/mesh_collect.sh start --bg --noslam --laptop-at $LAP $FORCE || { echo "recording did not start: nothing started, the rover did not move"; exit 1; }
  read STAMP _ < $STATE
  EV=$OUT/mission_${STAMP}_events.log
  echo "$(date +%T)  mission $STAMP: $([ $STILL = 1 ] && echo 'still (mapping only)' || ([ $ATTACH = 1 ] && echo attach || echo "explore $MIN min")), laptop at $LAP" > $EV
  echo $$ > $MPID
  # ---- 3 optional RViz: opened after all checks and the recording; the rover command waits until it is up.
  # An RViz left from earlier is closed first (fresh settings, and this mission owns what it closes at the end).
  VPID=""
  if [ $VIEW = 1 ]; then
    close_view
    setsid nohup $HERE/mesh_view.sh > $OUT/logs/mission_view.log 2>&1 < /dev/null & VPID=$!
    echo "RViz (mesh view) opening ..."
    for i in $(seq 1 30); do pgrep -f "__node:=rviz_mesh" >/dev/null && break; sleep 0.5; done
    if pgrep -f "__node:=rviz_mesh" >/dev/null; then sleep 4; echo "RViz is up"
    else echo "WARNING: RViz did not open (see $OUT/logs/mission_view.log) - going on without it"; fi
  fi
  # ---- 4 rover command
  if [ $ATTACH = 1 ]; then echo ">>> attaching to the run already going on the rover (no start command sent)"
  else
    if [ $STILL = 1 ]; then CMD=mapping; echo ">>> starting SLAM mapping only (no exploration): the rover stays still"
    else CMD="explore $MIN"; echo ">>> starting exploration, $MIN min. Start-up ~45 s, then the rover MOVES 0.6 m straight and explores."; fi
    A=$(timeout 30 python3 $HERE/rover_teleop.py $CMD | tail -1); echo "$A"
    if ! echo "$A" | grep -q "^OK"; then
      echo "$CMD was not accepted: recording stopped, the rover did not move"; rm -f $MPID; $HERE/mesh_collect.sh stop >/dev/null; exit 1
    fi
  fi
  rm -f $OUT/logs/mission.ended
  # ---- end watcher: the exploration timer fired (after this start), or SLAM was running and is gone
  ( sleep 20; SEEN=0
    while [ -f $STATE ]; do
      R=$($SSH $PI "{ [ $STILL = 0 ] && [ \$(stat -c %Y ~/rover_tests/logs/explore_timer.log 2>/dev/null || echo 0) -ge $PISTART ] && grep -q firing ~/rover_tests/logs/explore_timer.log && echo FIRED; } || { pgrep -f ^/opt/ros/jazzy/lib/slam_toolbox/ >/dev/null && echo SLAM; } || echo NOSLAM" < /dev/null)
      [ "$R" = SLAM ] && SEEN=1
      if [ "$R" = FIRED ] || { [ "$R" = NOSLAM ] && [ $SEEN = 1 ]; }; then
        echo "$(date +%T)  exploration ended on the rover (timer / stack stopped)" | tee -a $EV; touch $OUT/logs/mission.ended
        pkill -INT -f "comm_monitor.py $OUT/tf_blackbox_hops.log"; break
      fi
      sleep 5                              # no answer (link lost): keep waiting, the run goes on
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
  close_view                               # before mesh_collect stop: it would restart a receiver for RViz
  [ -f $STATE ] && $HERE/mesh_collect.sh stop
  $HERE/laptop_mesh.sh stop >/dev/null 2>&1
  rm -f $MPID $OUT/logs/mission.ended
  # ---- everything terminated? (the Pi stack needs up to ~25 s after the stop command)
  for i in $(seq 1 12); do L=$(leftovers); [ -z "$L" ] && break; sleep 3; done
  if [ -z "$L" ]; then echo "ALL STOPPED: nothing left running on the laptop or the Pi"
  else echo "STILL RUNNING after the stop (check):"; echo "$L" | cut -c1-120; fi
  echo "mission $STAMP done: $OUT/merged_$STAMP.csv  (score: merged_${STAMP}_score.txt, warnings: $(basename $EV))" ;;
stop)
  [ -f $MPID ] || { echo "no mission running"; exit 1; }
  pkill -INT -f "comm_monitor.py $OUT/tf_blackbox_hops.log" && echo "stop sent to the mission terminal" ;;
status)
  timeout 25 python3 $HERE/rover_teleop.py status
  [ -f $STATE ] && echo "recording since $(cut -d' ' -f3- $STATE)" || echo "not recording" ;;
*) sed -n 2,20p "$0" ;;
esac
