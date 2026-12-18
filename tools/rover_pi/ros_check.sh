#!/bin/bash
# Bridge health check (motor power may be off): topic rates, IMU at rest, odom at rest.
# Pass: /wheel/odom and /imu ~50 Hz, gyro z ~0, accel z ~ +9.8 (upright), no warnings.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
source $HERE/start_bridge.sh "" 60
sleep 2
echo "== topics"; ros2 topic list
echo "== rates"
(timeout -s INT 8 ros2 topic hz /wheel/odom 2>&1 | grep -E "average" | tail -1 | sed 's/^/odom: /') & P1=$!
(timeout -s INT 8 ros2 topic hz /imu 2>&1 | grep -E "average" | tail -1 | sed 's/^/imu:  /') & P2=$!
wait $P1 $P2
echo "== imu + odom at rest (2 s average)"
python3 - <<'PY'
import time, rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu
from nav_msgs.msg import Odometry
rclpy.init(); n = Node("ros_check"); I = []; O = []
n.create_subscription(Imu, "imu", lambda m: I.append((m.angular_velocity.z, m.linear_acceleration.x, m.linear_acceleration.y, m.linear_acceleration.z)), 50)
n.create_subscription(Odometry, "wheel/odom", lambda m: O.append((m.twist.twist.linear.x, m.twist.twist.angular.z)), 50)
t0 = time.time()
while time.time() - t0 < 10 and not (I and O): rclpy.spin_once(n, timeout_sec=0.01)
I.clear(); O.clear(); t0 = time.time()
while time.time() - t0 < 2.0: rclpy.spin_once(n, timeout_sec=0.01)
avg = lambda L, k: sum(x[k] for x in L) / max(1, len(L))
print("imu: %d msgs | gyro z %+.4f rad/s | accel x %+.2f y %+.2f z %+.2f m/s^2" % (len(I), avg(I,0), avg(I,1), avg(I,2), avg(I,3)))
print("odom: %d msgs | vx %+.3f m/s | wz %+.3f rad/s" % (len(O), avg(O,0), avg(O,1)))
n.destroy_node(); rclpy.shutdown()
PY
stop_bridge
