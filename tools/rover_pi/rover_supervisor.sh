#!/bin/bash
# Started by systemd (rover-supervisor.service). By hand, for a test: ~/rover_tests/rover_supervisor.sh
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source /opt/ros/jazzy/setup.bash
source ~/explorer_ws/install/setup.bash
exec python3 -u $HERE/rover_supervisor.py >> $HERE/logs/supervisor.log 2>&1
