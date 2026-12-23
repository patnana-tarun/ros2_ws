#!/bin/bash
# DATA COLLECTION over the mesh, run on the LAPTOP. Needs: mesh on (both), SLAM running on the Pi (mesh_drive.sh).
#   ./mesh_collect.sh start [--laptop-at X,Y] [--force] [--bg] [--mt] [--noslam: do not require SLAM running yet]   [--st] (default: receiver_one.py, one process;
#       --mt = the original multi-threaded one). A fresh receiver is started; recording start is confirmed.
#       checks the Pi clock (chrony, |offset| < 5 ms), starts the receiver if needed, starts the Pi's
#       distance logger (1 row/s, written on the Pi = no extra mesh traffic) and the receiver recording
#       (1 metrics row/s, runs until stop). --laptop-at: laptop position in the rover's START frame
#       (x forward, y left, m); default 0,0 = the rover starts next to the laptop.
#       Then stays in the terminal with a LIVE view (1 line/s: PDR, latency, jitter, kB/s, hop, TQ, distances)
#       while the CSVs are written. Ctrl+C there = stop + save. --bg = no live view (old behaviour).
#   ./mesh_collect.sh stop        (or Ctrl+C in the live view)
#       stops both, copies the Pi's distance CSV and writes the MERGED CSV + .xlsx:
#       every metrics row of this recording + odom_dist_m, path_m, slam_dist_m, speed_mps, odom_x/y, slam_x/y,
#       map_gap_s (the gap the row is in: counts up while no map arrives, the full gap when the next one does).
#       Then the receiver and the live view's ssh are STOPPED, so nothing keeps running or recording on the
#       laptop (SLAM on the Pi keeps running: stop it with Esc in mesh_drive.sh or mapping_stop.sh).
# Output: ~/ros2_ws/data/mesh_results_pi_to_laptop/merged_<stamp>.csv + .xlsx (+ distance_<stamp>.csv).
# The receiver's own CSVs (mesh_runs_hops.csv ...) are written by its unchanged code as before.
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=~/ros2_ws/data/mesh_results_pi_to_laptop; mkdir -p $OUT/logs
STATE=$OUT/logs/collect.state
PI=fyp@192.168.123.2
SSH="ssh -o ConnectTimeout=8 -o ServerAliveInterval=3 -o ServerAliveCountMax=3"   # never hang on a lost link
case "$1" in
start)
  [ -f $STATE ] && { echo "already recording since $(cut -d' ' -f3- $STATE) - run: $0 stop"; exit 1; }
  shift; LAP="0,0"; FORCE=0; VAR=one; BG=0; NOSLAM=0
  while [ -n "$1" ]; do case "$1" in --laptop-at) LAP=$2; shift;; --force) FORCE=1;; --st) VAR=st;; --mt) VAR=mt;; --one) VAR=one;; --bg) BG=1;; --noslam) NOSLAM=1;; esac; shift; done
  ping -c1 -W2 192.168.123.2 >/dev/null || { echo "Pi 192.168.123.2 not reachable over the mesh"; exit 1; }
  [ $NOSLAM = 1 ] || $SSH $PI 'pgrep -f ^/opt/ros/jazzy/lib/slam_toolbox/ >/dev/null' || { echo "SLAM is not running on the Pi: ssh -t $PI ~/rover_tests/mesh_drive.sh"; exit 1; }
  OFF=$($SSH $PI "chronyc tracking | awk '/System time/ {print (\$6==\"slow\" ? -\$4 : \$4)}'")
  echo "Pi clock offset: ${OFF:-?} s"
  python3 -c "import sys; sys.exit(0 if abs(float('${OFF:-9}')) < 0.005 else 1)" 2>/dev/null || {
    [ $FORCE = 1 ] && echo "WARNING: clock offset >= 5 ms, latency values will be off (--force)" \
    || { echo "Pi clock NOT synced (needs < 5 ms; latency depends on it). Try on the Pi: sudo chronyc makestep; or --force"; exit 1; }; }
  # a FRESH receiver for every recording (no idle receiver left over, no late command from an old session)
  $HERE/laptop_mesh.sh stop >/dev/null 2>&1
  $HERE/laptop_mesh.sh start $VAR || exit 1
  RXLOG=$(ls -t $OUT/logs/receiver_*.log | head -1)
  STAMP=$(date +%Y%m%d_%H%M%S)
  # ROVER_NET=mesh: the logger starts BEFORE the rover stack writes logs/net_mode, so set the mesh discovery
  # server explicitly (without it the logger saw nothing: 0 rows, 23 Dec 12:04)
  $SSH $PI "cd ~/rover_tests; ROVER_NET=mesh source env.sh >/dev/null; setsid nohup python3 distance_logger.py logs/distance_$STAMP.csv --laptop-at $LAP > logs/distance_logger.log 2>&1 < /dev/null & disown; sleep 3; tail -1 logs/distance_logger.log" < /dev/null
  # start the recording and CONFIRM it in the receiver's log (the command can be slow to arrive over the mesh)
  ok=0
  for try in 1 2 3; do
    $HERE/laptop_mesh.sh cmd start >/dev/null
    for i in $(seq 1 20); do grep -q "=== START" $RXLOG && { ok=1; break; }; sleep 0.5; done
    [ $ok = 1 ] && break; echo "start not confirmed yet (try $try)"
  done
  if [ $ok = 0 ]; then
    echo "FAILED: the receiver never started recording -> everything stopped, nothing recorded"
    $SSH $PI 'pkill -TERM -f "^python3 distance_logger.py"' < /dev/null; $HERE/laptop_mesh.sh stop >/dev/null; exit 1
  fi
  echo "receiver ($VAR): recording confirmed ($(grep "=== START" $RXLOG | tail -1 | grep -o "scenario [0-9]* run [0-9]*"))"
  echo "$STAMP $(date +%s.%N) $(date +%T)" > $STATE
  echo "RECORDING (1 row/s, laptop at $LAP in the start frame). Drive now; stop with: $0 stop"
  if [ $BG = 0 ]; then
    trap 'echo; "$0" stop; exit 0' INT              # Ctrl+C in the live view = stop + save
    python3 $HERE/mesh_live.py $OUT/tf_blackbox_hops.log rover_tests/logs/distance_$STAMP.csv $STATE
    trap - INT
  fi ;;
stop)
  [ -f $STATE ] || { echo "not recording"; exit 1; }
  read STAMP T0 _ < $STATE
  T1=$(date +%s.%N)
  timeout 6 $HERE/laptop_mesh.sh cmd stop >/dev/null 2>&1 && sleep 2   # end the run cleanly if it arrives within 6 s
  $HERE/laptop_mesh.sh stop                                    # ALWAYS stop the receiver: nothing keeps recording
  pkill -f "^ssh .*tail -n [+0-9]* -F rover_tests/logs/distance_$STAMP.csv" 2>/dev/null   # live view's ssh to the Pi
  $SSH $PI 'pkill -TERM -f "^python3 distance_logger.py"; sleep 1; tail -1 ~/rover_tests/logs/distance_logger.log'
  scp -q $PI:rover_tests/logs/distance_$STAMP.csv $OUT/ || echo "WARNING: could not copy the distance CSV from the Pi"
  rm -f $STATE
  python3 $HERE/merge_distance.py $OUT/mesh_runs_hops.csv $OUT/distance_$STAMP.csv $T0 $T1 $OUT/merged_$STAMP.csv $OUT/tf_blackbox_hops.log
  $HERE/csv_to_xlsx.sh $OUT/merged_$STAMP.csv
  # the mesh-only RViz (mesh_view.sh) reads /base/* from the receiver: give it an idle receiver again
  pgrep -f "__node:=rviz_mesh" >/dev/null && $HERE/laptop_mesh.sh start one ;;
*) sed -n 2,14p "$0" ;;
esac
