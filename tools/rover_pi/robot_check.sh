#!/bin/bash
# Full robot.launch.py lidar:=x2 check (motor power OFF, rover STILL for the first ~15 s: ESP32 reset +
# gyro calibration; the X2 stays OFF until /esp32/ready = true). Retries the launch up to 3x if the
# ESP32 does not start. Checks nodes, rates, TF, gyro calibration, 60 s yaw drift at rest with the X2
# spinning, then watches power / USB / FAULT for N s (default 300).
# Pass: 1x each of robot_state_publisher, esp32_bridge, ekf_filter_node, x2_lidar; gyro calibration
# accepted; /scan ~11, /wheel/odom + /imu ~50, /odom ~30 Hz; odom -> laser_frame resolves;
# yaw drift < 1 deg / 60 s; under-voltage alarm always 0, no USB disconnect, no FAULT.
# NOTE: background jobs in a script ignore SIGINT -> stop with SIGTERM to the process group.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
DUR=${1:-300}
UV=/sys/class/hwmon/hwmon1/in0_lcrit_alarm
LOG=$HERE/logs/robot_launch_last.log
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar"
for p in "$ESP_PORT" "$LIDAR_PORT"; do [ -e "$p" ] || { echo "NOT FOUND: $p"; exit 1; }; done
pgrep -f "$NODES" >/dev/null && { echo "ROS nodes already running - stop them first:"; pgrep -af "$NODES"; exit 1; }
# Start the ros2 CLI daemon detached FIRST: if a piped `ros2 ...` starts it, the daemon inherits
# that pipe, keeps it open forever and the pipeline (and the script) hangs.
ros2 daemon stop >/dev/null 2>&1; ros2 daemon start >/dev/null 2>&1 </dev/null
K0=$(sudo -n dmesg 2>/dev/null | wc -l)
echo "under-voltage alarm at start: $(cat $UV)"
LPID=""
stop_launch() {
  [ -n "$LPID" ] && kill -TERM -- -$LPID 2>/dev/null
  for i in $(seq 1 20); do pgrep -f "$NODES" >/dev/null || break; sleep 0.5; done
  pgrep -f "$NODES" >/dev/null && { echo "(nodes still alive after 10 s -> SIGKILL)"; pkill -KILL -f "$NODES"; sleep 1; }
}
trap 'stop_launch; exit 1' INT TERM
ok=0
for a in 1 2 3; do
  setsid ros2 launch explorer_bringup robot.launch.py lidar:=x2 esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT > $LOG 2>&1 &
  LPID=$!
  for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true" $LOG && { ok=1; break; }; done
  [ $ok = 1 ] && { echo "launch attempt $a: esp32/ready = true after ~$((s / 2)) s"; break; }
  echo "launch attempt $a: ESP32 not ready in 20 s - restarting"; stop_launch; sleep 2
done
[ $ok = 1 ] || { echo "GAVE UP: ESP32 never got ready (./check_esp32.py)"; stop_launch; exit 1; }
echo "== ESP32 calibration lines"; grep -E "gyro (bias|calibration)|re-calibrate|NOT calibrated" $LOG | sed 's/.*ESP32: //; s/.*\]: //'
sleep 4
echo "== nodes (each must appear once)"; timeout -k 2 15 ros2 node list --no-daemon 2>/dev/null </dev/null | sort | uniq -c | grep -v transform_listener
echo "== rates"
timeout -k 2 20 python3 $HERE/rates.py 8 /scan:LaserScan /wheel/odom:Odometry /imu:Imu /odom:Odometry
echo "== TF + scan objects within 0.7 m (front wall ~0 deg, box ~+90 deg)"
python3 - <<'PY'
import time, rclpy, tf2_ros
rclpy.init(); n = rclpy.create_node("tf_check"); b = tf2_ros.Buffer(); tf2_ros.TransformListener(b, n)
t0 = time.time(); res = {}
while time.time() - t0 < 5 and len(res) < 2:
    rclpy.spin_once(n, timeout_sec=0.1)
    for p, c in (("odom", "laser_frame"), ("base_footprint", "laser_frame")):
        try: res[(p, c)] = b.lookup_transform(p, c, rclpy.time.Time()).transform.translation
        except Exception: pass
for (p, c), v in res.items(): print("%s -> %s: (%.3f, %.3f, %.3f)" % (p, c, v.x, v.y, v.z))
if len(res) < 2: print("TF FAIL: missing", [k for k in (("odom", "laser_frame"), ("base_footprint", "laser_frame")) if k not in res])
PY
python3 $HERE/lidar_offset.py 2 0.7
echo "== yaw drift at rest, X2 spinning (60 s, EKF /odom)"
python3 - <<'PY'
import math, time, rclpy
from nav_msgs.msg import Odometry
rclpy.init(); n = rclpy.create_node("drift"); Y = []
n.create_subscription(Odometry, "odom", lambda m: Y.append((time.time(), 2 * math.atan2(m.pose.pose.orientation.z, m.pose.pose.orientation.w), m.pose.pose.position.x, m.pose.pose.position.y)), 10)
t0 = time.time()
while time.time() - t0 < 60: rclpy.spin_once(n, timeout_sec=0.1)
d = math.degrees((Y[-1][1] - Y[0][1] + math.pi) % (2 * math.pi) - math.pi)
print("yaw drift %+.2f deg in %.0f s | x/y moved %.3f / %.3f m | %s" % (d, Y[-1][0] - Y[0][0],
      Y[-1][2] - Y[0][2], Y[-1][3] - Y[0][3], "PASS" if abs(d) < 1.0 else "CHECK (want < 1 deg)"))
PY
echo "== watching power / USB / FAULT / ready for $DUR s (line every 30 s)"
T0=$(date +%s); uvmax=0
while [ $(( $(date +%s) - T0 )) -lt $DUR ]; do
  sleep 10
  u=$(cat $UV); [ "$u" -gt $uvmax ] && uvmax=$u
  el=$(( $(date +%s) - T0 ))
  if [ $(( el % 30 )) -lt 10 ]; then
    usb=$(sudo -n dmesg 2>/dev/null | tail -n +$((K0 + 1)) | grep -ciE "usb.*disconnect|under-voltage")
    echo "$el s | under-voltage now $u | usb/voltage kernel msgs $usb | FAULT $(grep -c FAULT $LOG) | ready=false events $(grep -c 'ready = false' $LOG) | temp $(( $(cat /sys/class/hwmon/hwmon0/temp1_input) / 1000 )) C"
  fi
done
echo "== rates at the end"
timeout -k 2 20 python3 $HERE/rates.py 6 /scan:LaserScan /odom:Odometry
stop_launch
echo "== SUMMARY: under-voltage max $uvmax | new kernel usb/voltage msgs:"
sudo -n dmesg 2>/dev/null | tail -n +$((K0 + 1)) | grep -iE "usb|voltage|cp210" | tail -5
echo "== launch log warnings/errors (counted)"
grep -E "WARN|ERROR|FAULT|REJECTED|died|exit code|paused|resumed" $LOG | sed 's/\[[0-9.]*\]//g' | sort | uniq -c | sort -rn | head -12
