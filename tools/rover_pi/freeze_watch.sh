#!/bin/bash
# Freeze watcher for an autonomous run (2026-12-19, run 11: the Nav2 container froze at ~200 s).
#   ~/rover_tests/freeze_watch.sh SECONDS        (started by hand after explore_start.sh)
# Every 5 s: CPU seconds used by the Nav2 container, x2_lidar, slam_toolbox, esp32_bridge + load
# -> logs/freeze_watch.log. If the container used < 0.05 CPU-s in 10 s while still alive (a live
# container never idles that low), dump its thread stacks (gdb), states and kernel wait channels
# once -> logs/freeze_dump_<time>.txt. Also dumps when explore_coordinator logs "no answer from Nav2"
# (its request watchdog): a PARTIAL freeze (planner / controller / smoother stuck, costmaps still busy,
# mesh run 2026-12-19) never idles the whole container.
HERE=$(cd "$(dirname "$0")" && pwd); LOG=$HERE/logs/freeze_watch.log; ELOG=$HERE/logs/explore_last.log; END=$(( $(date +%s) + ${1:-360} ))
cpu() { local p=$1; [ -n "$p" ] && [ -r /proc/$p/stat ] && awk '{printf "%.2f", ($14+$15)/100}' /proc/$p/stat || echo -; }
pid() { pgrep -f "$1" | head -1; }
echo "$(date +%T) watching until $(date -d @$END +%T)" > $LOG
prev=""; idle=0; dumped=0
while [ $(date +%s) -lt $END ]; do
  C=$(pid "component_container_isolated.*nav2_container"); X=$(pid "lib/explorer_bringup/x2_lidar")
  S=$(pid sync_slam_toolbox_node); B=$(pid "lib/explorer_bringup/esp32_bridge")
  c=$(cpu $C)
  echo "$(date +%T) load $(cut -d' ' -f1 /proc/loadavg) nav2 $c x2 $(cpu $X) slam $(cpu $S) bridge $(cpu $B)" >> $LOG
  if [ -n "$prev" ] && [ "$c" != - ] && [ "$prev" != - ]; then
    if awk -v a=$c -v b=$prev 'BEGIN{exit !(a-b < 0.025)}'; then idle=$((idle+1)); else idle=0; fi
    why=""; [ $idle -ge 2 ] && why="container idle"
    grep -q "no answer from Nav2" $ELOG 2>/dev/null && why="${why:+$why + }coordinator: no answer from Nav2"
    if [ -n "$why" ] && [ $dumped = 0 ]; then
      D=$HERE/logs/freeze_dump_$(date +%H%M%S).txt; dumped=1
      echo "$(date +%T) NAV2 FROZE? ($why) dumping to $D" >> $LOG
      { echo "== threads (state, wchan)"; for t in /proc/$C/task/*; do echo "$(basename $t) $(awk '{print $3}' $t/stat) $(cat $t/wchan) $(cat $t/comm)"; done
        echo "== x2_lidar threads"; for t in /proc/$X/task/*; do echo "$(basename $t) $(awk '{print $3}' $t/stat) $(cat $t/wchan) $(cat $t/comm)"; done
        echo "== gdb nav2_container"; sudo timeout 60 gdb -p $C -batch -ex "thread apply all bt 25" 2>&1
        echo "== gdb x2_lidar"; sudo timeout 40 gdb -p $X -batch -ex "thread apply all bt 15" 2>&1
        echo "== top"; top -bn1 | head -25; } > $D 2>&1
      echo "$(date +%T) dump done" >> $LOG
    fi
  fi
  prev=$c; sleep 5
done
echo "$(date +%T) watch ended" >> $LOG
