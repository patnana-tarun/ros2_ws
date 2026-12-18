#!/bin/bash
# X2 LiDAR through ROS (no ESP32 needed, motor power may be OFF): starts x2_lidar on $LIDAR_PORT,
# runs ./lidar_check.py for N s (default 60), stops it, reports warnings + Pi under-voltage.
# Pass: ~11 Hz, 360 ranges, ~200 valid, no gap >= 0.5 s, under-voltage alarm 0, no USB drop.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
UV=/sys/class/hwmon/hwmon1/in0_lcrit_alarm   # rpi_volt: 1 = under-voltage now
K0=$(sudo -n dmesg 2>/dev/null | wc -l)
echo "under-voltage alarm before: $(cat $UV 2>/dev/null) | X2 port: $LIDAR_PORT"
[ -e "$LIDAR_PORT" ] || { echo "X2 NOT FOUND at $LIDAR_PORT (black USB, top socket?)"; exit 1; }
LOG=$HERE/logs/x2_lidar_last.log
timeout -s INT $(( ${1:-60} + 30 )) ros2 run explorer_bringup x2_lidar --ros-args \
    --params-file $ROBOT_YAML -p port:=$LIDAR_PORT > $LOG 2>&1 &
python3 $HERE/lidar_check.py ${1:-60}
pkill -INT -f "explorer_bringup/x2_lidar"; sleep 2
echo "under-voltage alarm after: $(cat $UV 2>/dev/null)"
echo "== x2_lidar messages"; grep -E "WARN|ERROR|lost|cannot" $LOG | sort | uniq -c | head
echo "== new kernel USB/voltage messages during the test"
sudo -n dmesg 2>/dev/null | tail -n +$((K0 + 1)) | grep -iE "voltage|usb|cp210" | tail -5
