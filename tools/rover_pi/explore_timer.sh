#!/bin/bash
# Auto stop for explore_start.sh (MINUTES=N): sleeps N minutes, then explore_stop.sh NAME (saves the map).
# Logs to logs/explore_timer.log; its pid is in logs/explore_timer.pid (explore_stop.sh kills it on a manual stop).
HERE=$(cd "$(dirname "$0")" && pwd); MIN=$1; NAME=$2
echo $$ > $HERE/logs/explore_timer.pid
echo "$(date '+%T') armed: stop + save $NAME in $MIN min (pid $$)"
sleep $(( MIN * 60 ))
echo "$(date '+%T') firing"
$HERE/explore_stop.sh $NAME
echo "$(date '+%T') done"
