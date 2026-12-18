#!/bin/bash
# FLOOR spin test via the ROS bridge: 6 spins (left/right at 1.0, 1.5, 2.0 rad/s), 4 s each.
# Rover on the floor, >= 1.5 m clear, NO cables to anything off the rover, motor power ON
# (10 k pull-downs fitted -> power may be on while the ESP32 resets). Hands off ~15 s at start.
# Usage: ./spin_test.sh [track_width=0.376] [--arc]
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
TRACK=${1:-0.376}; [[ "$TRACK" == --* ]] && TRACK=0.376
source $HERE/start_bridge.sh $TRACK 120
sleep 3
python3 $HERE/spin_node.py $TRACK "$@"
stop_bridge
