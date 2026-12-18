# Sourced by the ROS test scripts: start esp32_bridge in the background, wait until the ESP32
# telemetry is ON, retry up to 3 times. Args: $1 = track_width (optional), $2 = max run seconds.
TRACK_ARG=""; [ -n "$1" ] && TRACK_ARG="-p track_width:=$1"
BRIDGE_LOG=$HERE/logs/bridge_last.log
ok=0
for a in 1 2 3; do
  timeout -s INT ${2:-120} ros2 run explorer_bringup esp32_bridge --ros-args --params-file $ROBOT_YAML \
      -p port:=$ESP_PORT $TRACK_ARG > $BRIDGE_LOG 2>&1 &
  for s in $(seq 1 24); do sleep 0.5; grep -q "telemetry ON" $BRIDGE_LOG && { ok=1; break; }; done
  [ $ok = 1 ] && { echo "bridge attempt $a: ESP32 booted, telemetry ON"; break; }
  echo "bridge attempt $a: no telemetry in 12 s - restarting"; pkill -INT -f esp32_bridge; sleep 3
done
[ $ok = 1 ] || { echo "GAVE UP: ESP32 never started (check USB / power: ./check_esp32.py)"; exit 1; }
stop_bridge() {
  pkill -INT -f esp32_bridge; sleep 2
  echo "== ESP32 / bridge messages"
  grep -E "effective track|gyro bias|FAULT|WATCHDOG|REJECTED|WARN|ERROR|no telemetry" $BRIDGE_LOG \
    | sed 's/\[[A-Z]*\] \[[0-9.]*\] //; s/(\/dev[^)]*)//; s/, total [0-9]*//' | sort | uniq -c | head
}
