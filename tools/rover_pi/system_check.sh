#!/bin/bash
# ONE-COMMAND CHECK of the whole rover stack from a clean start (motor power OFF, rover STILL):
#   A preflight -> B start mapping.launch.py (robot + EKF + X2 + SLAM Toolbox, retry) -> C stack checks
#   -> D REAL ESP32 USB drop (unbind/bind; ESP32 stays powered; tests the /esp32/ready X2 pause)
#   -> E soak -> F clean stop. Ends with "SYSTEM CHECK: N passed, M failed".
# Usage: ./system_check.sh [soak_s=120] [--no-drop]
# NOTE: background jobs in a script ignore SIGINT -> everything is stopped with SIGTERM to the group.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
SOAK=${1:-120}; DROP=1; [ "$2" = "--no-drop" ] && DROP=0
LOG=$HERE/logs/system_launch_last.log
NODES="lib/robot_state_publisher/robot_state_publisher|lib/robot_localization/ekf_node|lib/explorer_bringup/esp32_bridge|lib/explorer_bringup/x2_lidar|lib/slam_toolbox/"
UV=/sys/class/hwmon/hwmon1/in0_lcrit_alarm
F=0; fail() { echo "[FAIL] $*"; F=$((F + 1)); }; pass() { echo "[PASS] $*"; }

echo "== A. preflight"
pgrep -f "$NODES" >/dev/null && { echo "ROS nodes already running - stop them first:"; pgrep -af "$NODES" | cut -c1-120; exit 1; }
for v in ESP_PORT LIDAR_PORT; do
  p=${!v}; [ -e "$p" ] && pass "$v present ($(basename $(readlink -f $p)))" || fail "$v missing: $p"
done
[ "$(readlink -f $ESP_PORT)" != "$(readlink -f $LIDAR_PORT)" ] && pass "ESP32 and X2 are different devices" || fail "ESP32 and X2 ports are the same device"
ESP_TTY=$(basename $(readlink -f $ESP_PORT))
USBDEV=$(basename $(dirname $(dirname $(readlink -f /sys/class/tty/$ESP_TTY/device))))
echo "     ESP32 USB device: $USBDEV"
BR=$(ros2 pkg prefix explorer_bringup)/lib/python3.12/site-packages/explorer_bringup
grep -q "esp32/ready" $BR/esp32_bridge.py && grep -q pause_topic $BR/x2_lidar.py && pass "workspace has the ready/pause build" || fail "old build in ~/explorer_ws (rebuild)"
grep -q "angle_offset_deg: 180.0" $ROBOT_YAML && pass "robot.yaml angle_offset_deg 180" || fail "robot.yaml angle_offset_deg is not 180"
grep -q real_lidar $(ros2 pkg prefix explorer_description)/share/explorer_description/urdf/explorer.urdf.xacro && pass "URDF has real_lidar" || fail "URDF without real_lidar"
[ "$(cat $UV)" = 0 ] && pass "under-voltage alarm 0" || fail "under-voltage alarm $(cat $UV)"
echo "     temp $(( $(cat /sys/class/hwmon/hwmon0/temp1_input) / 1000 )) C | load $(cut -d' ' -f1-3 /proc/loadavg) | free disk $(df -h ~ | awk 'NR==2{print $4}')"
sudo -n true 2>/dev/null || { echo "     (no passwordless sudo -> USB drop test skipped)"; DROP=0; }
[ $DROP = 1 ] || USBDEV=none
ros2 daemon stop >/dev/null 2>&1; ros2 daemon start >/dev/null 2>&1 </dev/null
K0=$(sudo -n dmesg 2>/dev/null | wc -l)

echo "== B. start mapping.launch.py (rover STILL ~15 s)"
LPID=""
stop_launch() {
  [ -n "$LPID" ] && kill -TERM -- -$LPID 2>/dev/null
  for i in $(seq 1 30); do pgrep -f "$NODES" >/dev/null || break; sleep 0.5; done
  pgrep -f "$NODES" >/dev/null && { echo "(nodes still alive after 15 s -> SIGKILL)"; pkill -KILL -f "$NODES"; sleep 1; }
}
trap 'stop_launch; exit 1' INT TERM
ok=0
for a in 1 2 3; do
  setsid ros2 launch explorer_bringup mapping.launch.py esp_port:=$ESP_PORT lidar_port:=$LIDAR_PORT > $LOG 2>&1 &
  LPID=$!
  for s in $(seq 1 40); do sleep 0.5; grep -q "esp32/ready = true" $LOG && { ok=1; break; }; done
  [ $ok = 1 ] && { pass "start attempt $a: esp32/ready = true after ~$((s / 2)) s"; break; }
  echo "     start attempt $a: ESP32 not ready in 20 s - restarting"; stop_launch; sleep 2
done
[ $ok = 1 ] || { fail "ESP32 never got ready (./check_esp32.py)"; stop_launch; exit 1; }

python3 $HERE/system_check.py $SOAK $LOG $USBDEV; PYRC=$?
echo "== CPU per process (top)"; top -b -n1 -o %CPU | sed -n 7,14p | awk '{printf "     %5s%% %s\n", $9, $12}'

echo "== F. stop"
stop_launch
pgrep -f "$NODES" >/dev/null && fail "nodes left after stop" || pass "clean stop, no nodes left"
echo "== new kernel USB / voltage messages"
sudo -n dmesg 2>/dev/null | tail -n +$((K0 + 1)) | grep -iE "usb|voltage|cp210" | sed 's/^/     /' | tail -12
echo "== launch log: warnings / errors (counted)"
grep -E "WARN|ERROR|FAULT|REJECTED|NOT calibrated|died|exit code|lost" $LOG | sed 's/\[[0-9.]*\]//g' | sort | uniq -c | sort -rn | head -15
echo
[ $F = 0 ] && [ $PYRC = 0 ] && echo "ALL PASS (preflight + stack + drop + soak)" || echo "SOMETHING FAILED: preflight/start fails $F, checks rc $PYRC (see FAIL lines above)"
