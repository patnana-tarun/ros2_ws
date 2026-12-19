#!/bin/bash
# Take over from Nav2 during an exploration run; quit = hand back. From the laptop:
#     ssh -t fyp@<pi> ~/rover_tests/takeover.sh [--direct] [speed arc spin]      (help: takeover.py)
HERE=$(cd "$(dirname "$0")" && pwd)
pgrep -f "__node:=explore_coordinator|lib/explorer_exploration/explore_coordinator" >/dev/null \
  || { echo "no exploration running (start: ~/rover_tests/explore_start.sh); for plain hand driving use drive_keys.sh"; exit 1; }
export ROVER_PEER=$(cat $HERE/logs/peer 2>/dev/null)      # the same ROS graph as the running exploration
source $HERE/env.sh >/dev/null 2>&1
exec python3 $HERE/takeover.py "$@"
