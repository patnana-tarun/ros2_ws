#!/bin/bash
# angle_offset_deg calibration (X2 only, motor power may be OFF): starts x2_lidar on $LIDAR_PORT with
# the offset from robot.yaml (or $1 to try another one), lists the objects within 1.2 m (./lidar_offset.py).
# Pass after calibration: object straight ahead at 0 +-2 deg, object on the left at about +90 deg.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
[ -e "$LIDAR_PORT" ] || { echo "X2 NOT FOUND at $LIDAR_PORT"; exit 1; }
OFF_ARG=""; [ -n "$1" ] && OFF_ARG="-p angle_offset_deg:=$1"
echo "angle_offset_deg: ${1:-from robot.yaml ($(grep angle_offset_deg $ROBOT_YAML | awk '{print $2}'))}"
timeout -s INT 40 ros2 run explorer_bringup x2_lidar --ros-args --params-file $ROBOT_YAML \
    -p port:=$LIDAR_PORT $OFF_ARG > $HERE/logs/x2_lidar_last.log 2>&1 &
python3 $HERE/lidar_offset.py ${2:-3} ${3:-1.2}
pkill -INT -f "explorer_bringup/x2_lidar"; sleep 2
