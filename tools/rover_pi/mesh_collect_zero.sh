#!/bin/bash
# DATA COLLECTION over the mesh for the PI ZERO 2W relay scenario (2026-12-25), run on the LAPTOP.
# The same as mesh_collect.sh (same receiver, same black-box log, same distance logger, same merged CSV/xlsx/score)
# plus the two Pi Zero scores of comm_quality_zero.py:
#   Q-ZERO4  the v2 metrics with the Pi Zero weights        Q-BEST4  map delivery, map age, TF PDR, TF silence
# each with its own level (OK / WATCH / WARNING / DEPLOY, ROVER / OFF), in the live view and in the merged CSV
# (zb_*, z4_*, b4_* columns) and _score.txt ('PI ZERO SCORES' block). mesh_collect.sh, mesh_live.py,
# merge_distance.py and comm_quality.py are NOT changed: the Pi 4 setup works as before.
#   ./mesh_collect_zero.sh start [--laptop-at X,Y] [--force] [--bg] [--mt] [--st]   (as mesh_collect.sh)
#   ./mesh_collect_zero.sh stop        (or Ctrl+C in the live view)
# Shares mesh_collect.sh's state file: only one recording at a time. A recording started here and stopped with
# mesh_collect.sh stop gets no Pi Zero columns: add them later with merge_zero.py --add MERGED.csv BLACKBOX.log
# 2026-12-26: + Q-NEW4 (TF x3 + the laptop's batctl o TQ) and DROP (when to drop the carried Pi Zero). The TQ comes
# from tq_logger_zero.py (logs/tq_STAMP.csv, 1 row/s), started here and passed to merge_zero.py --tq.
# 2026-12-27 (integration steps 2+3, information only): the live view writes the NODE state each second, the laptop's
# node_state_pub.py sends it on /mesh/node_state (1 Hz), the rover's node_state_listener.py only logs it
# (Pi: logs/node_state_STAMP.csv + logs/node_state_listener_STAMP.log, own LINK-LOST after 5 s). Off: NODE_PUB=0.
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=~/ros2_ws/data/mesh_results_pi_to_laptop; mkdir -p $OUT/logs
STATE=$OUT/logs/collect.state
PI=fyp@192.168.123.2
# stop the Pi's distance logger of this recording, found by an anchored pattern, by PID
stop_logger() {
  ssh $PI "P=\$(pgrep -f '^python3 distance_logger\.py logs/distance_$1\.csv'); [ -n \"\$P\" ] && kill -TERM \$P; $2" < /dev/null
}
case "$1" in
start)
  [ -f $STATE ] && { echo "already recording since $(cut -d' ' -f3- $STATE) - run: $0 stop"; exit 1; }
  shift; LAP="0,0"; FORCE=0; VAR=one; BG=0
  while [ -n "$1" ]; do case "$1" in --laptop-at) LAP=$2; shift;; --force) FORCE=1;; --st) VAR=st;; --mt) VAR=mt;; --one) VAR=one;; --bg) BG=1;; esac; shift; done
  ping -c1 -W2 192.168.123.2 >/dev/null || { echo "Pi 192.168.123.2 not reachable over the mesh"; exit 1; }
  ssh -o ConnectTimeout=8 $PI 'pgrep -f "^[^ ]*/lib/slam_toolbox/" >/dev/null' || { echo "SLAM is not running on the Pi: ssh -t $PI ~/rover_tests/mesh_drive.sh"; exit 1; }
  OFF=$(ssh $PI "chronyc tracking | awk '/System time/ {print (\$6==\"slow\" ? -\$4 : \$4)}'")
  echo "Pi clock offset: ${OFF:-?} s"
  python3 -c "import sys; sys.exit(0 if abs(float('${OFF:-9}')) < 0.005 else 1)" 2>/dev/null || {
    [ $FORCE = 1 ] && echo "WARNING: clock offset >= 5 ms, latency values will be off (--force)" \
    || { echo "Pi clock NOT synced (needs < 5 ms; latency depends on it). Try on the Pi: sudo chronyc makestep; or --force"; exit 1; }; }
  $HERE/laptop_mesh.sh stop >/dev/null 2>&1
  $HERE/laptop_mesh.sh start $VAR || exit 1
  RXLOG=$(ls -t $OUT/logs/receiver_*.log | head -1)
  STAMP=$(date +%Y%m%d_%H%M%S)
  ssh $PI "cd ~/rover_tests; source env.sh >/dev/null; setsid nohup python3 distance_logger.py logs/distance_$STAMP.csv --laptop-at $LAP > logs/distance_logger.log 2>&1 < /dev/null & disown; sleep 3; tail -1 logs/distance_logger.log" < /dev/null
  ok=0
  for try in 1 2 3; do
    $HERE/laptop_mesh.sh cmd start >/dev/null
    for i in $(seq 1 20); do grep -q "=== START" $RXLOG && { ok=1; break; }; sleep 0.5; done
    [ $ok = 1 ] && break; echo "start not confirmed yet (try $try)"
  done
  if [ $ok = 0 ]; then
    echo "FAILED: the receiver never started recording -> everything stopped, nothing recorded"
    stop_logger $STAMP; $HERE/laptop_mesh.sh stop >/dev/null; exit 1
  fi
  echo "receiver ($VAR): recording confirmed ($(grep "=== START" $RXLOG | tail -1 | grep -o "scenario [0-9]* run [0-9]*"))"
  echo "$STAMP $(date +%s.%N) $(date +%T)" > $STATE
  setsid nohup python3 -u $HERE/tq_logger_zero.py $OUT/logs/tq_$STAMP.csv $STATE > $OUT/logs/tq_logger.log 2>&1 < /dev/null &
  echo $! > $OUT/logs/tq_logger.pid
  if [ "${NODE_PUB:-1}" = 1 ]; then          # integration steps 2+3: laptop -> rover NODE state, logged on the rover
    ssh $PI "cd ~/rover_tests; ROVER_NET=mesh source env.sh >/dev/null; setsid nohup python3 -u node_state_listener.py logs/node_state_$STAMP.csv > logs/node_state_listener_$STAMP.log 2>&1 < /dev/null & disown" < /dev/null
    ( source /opt/ros/jazzy/setup.bash; export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_DOMAIN_ID=34 ROS_LOCALHOST_ONLY=0 \
        ROS_DISCOVERY_SERVER=192.168.123.2:11811 FASTRTPS_DEFAULT_PROFILES_FILE=$HERE/super_client_pi.xml
      unset ROS_AUTOMATIC_DISCOVERY_RANGE ROS_STATIC_PEERS
      setsid nohup python3 -u $HERE/node_state_pub.py $OUT/logs/node_state.json > $OUT/logs/node_state_pub.log 2>&1 < /dev/null &
      echo $! > $OUT/logs/node_state_pub.pid )
    echo "NODE state -> rover: /mesh/node_state (rover log: rover_tests/logs/node_state_listener_$STAMP.log)"
  fi
  echo "RECORDING, Pi Zero scenario (1 row/s, laptop at $LAP in the start frame). Drive now; stop with: $0 stop"
  if [ $BG = 0 ]; then
    trap 'echo; "$0" stop; exit 0' INT
    python3 $HERE/mesh_live_zero.py $OUT/tf_blackbox_hops.log rover_tests/logs/distance_$STAMP.csv $STATE \
      --state-out=$OUT/logs/node_state.json
    trap - INT
  fi ;;
stop)
  [ -f $STATE ] || { echo "not recording"; exit 1; }
  read STAMP T0 _ < $STATE
  T1=$(date +%s.%N)
  timeout 6 $HERE/laptop_mesh.sh cmd stop >/dev/null 2>&1 && sleep 2
  $HERE/laptop_mesh.sh stop
  P=$(pgrep -f "^ssh -o ConnectTimeout=8 $PI tail -n 2 -F rover_tests/logs/distance_${STAMP}\.csv"); [ -n "$P" ] && kill $P
  stop_logger $STAMP "sleep 1; tail -1 ~/rover_tests/logs/distance_logger.log"
  scp -q $PI:rover_tests/logs/distance_$STAMP.csv $OUT/ || echo "WARNING: could not copy the distance CSV from the Pi"
  rm -f $STATE
  TP=$(cat $OUT/logs/tq_logger.pid 2>/dev/null)     # the TQ logger of this recording, by PID
  [ -n "$TP" ] && ps -p $TP -o args= | grep -q "tq_logger_zero\.py" && kill -TERM $TP
  rm -f $OUT/logs/tq_logger.pid
  NP=$(cat $OUT/logs/node_state_pub.pid 2>/dev/null)   # the NODE state publisher of this recording, by PID
  [ -n "$NP" ] && ps -p $NP -o args= | grep -q "node_state_pub\.py" && kill -INT $NP
  rm -f $OUT/logs/node_state_pub.pid $OUT/logs/node_state.json
  ssh $PI "P=\$(pgrep -f '^python3 -u node_state_listener\.py logs/node_state_${STAMP}\.csv'); [ -n \"\$P\" ] && kill -INT \$P; sleep 1; tail -1 ~/rover_tests/logs/node_state_listener_$STAMP.log" < /dev/null
  python3 $HERE/merge_zero.py $OUT/mesh_runs_hops.csv $OUT/distance_$STAMP.csv $T0 $T1 $OUT/merged_$STAMP.csv $OUT/tf_blackbox_hops.log --tq $OUT/logs/tq_$STAMP.csv
  $HERE/csv_to_xlsx.sh $OUT/merged_$STAMP.csv
  pgrep -f "^[^ ]*rviz2 -d [^ ]*mesh_view\.rviz --ros-args -r __node:=rviz_mesh" >/dev/null && $HERE/laptop_mesh.sh start one ;;
*) sed -n 2,13p "$0" ;;
esac
