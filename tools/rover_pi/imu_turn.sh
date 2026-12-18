#!/bin/bash
# IMU hand-turn check (motor power OFF, rover upright). After "telemetry ON": wait 5 s, turn the
# rover 90 deg LEFT by hand, hold, turn back, hold. Records 40 s.
# Pass: accel z ~ +9.8, left turn POSITIVE ~ +90 deg, back to ~0 deg.
HERE=$(cd "$(dirname "$0")" && pwd); mkdir -p $HERE/logs
source $HERE/env.sh
source $HERE/start_bridge.sh "" 70
echo ">>> NOW: wait 5 s, then turn 90 deg LEFT, hold ~10 s, turn back, hold"
python3 - <<'PY'
import math, time, rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu
rclpy.init(); n = Node("imu_turn"); d = []; t0 = time.time()
n.create_subscription(Imu, "imu", lambda m: d.append((time.time()-t0, m.angular_velocity.z, m.linear_acceleration.z)), 50)
while time.time() - t0 < 40: rclpy.spin_once(n, timeout_sec=0.01)
az = [a for t, g, a in d if t < 4]; h = 0; hs = []
for (t1, g1, _), (t2, g2, _) in zip(d, d[1:]):
    h += g2 * (t2 - t1); hs.append((t2, math.degrees(h)))
print("accel z at rest %.2f m/s^2 | heading max %+.1f deg, min %+.1f deg, final %+.1f deg" % (
    sum(az)/max(1,len(az)), max(x for _, x in hs), min(x for _, x in hs), hs[-1][1]))
for tt in range(0, 41, 4):
    c = min(hs, key=lambda x: abs(x[0]-tt)); print("  t=%2d s heading %+6.1f deg" % (tt, c[1]))
n.destroy_node(); rclpy.shutdown()
PY
stop_bridge
