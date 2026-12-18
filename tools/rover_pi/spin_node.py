#!/usr/bin/env python3
"""ROS node used by spin_test.sh: publishes /cmd_vel spins, records /wheel/odom + /imu.
Args: track_width_used  [--arc]   (bridge must already be running with the same track)"""
import math, sys, time
import rclpy
from rclpy.node import Node
from geometry_msgs.msg import TwistStamped
from nav_msgs.msg import Odometry
from sensor_msgs.msg import Imu
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from rover_link import log_path
TRACK = float(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else 0.376
RUNS = [(0, 1.0), (0, -1.0), (0, 1.5), (0, -1.5), (0, 2.0), (0, -2.0)]
if "--arc" in sys.argv:
    RUNS.append((0.3, 0.5))
START, RUN, PAUSE = 6.0, 4.0, 2.0
rclpy.init(); n = Node("spin_test")
pub = n.create_publisher(TwistStamped, "cmd_vel", 10)
odom, imu = [], []
t0 = time.time()
n.create_subscription(Odometry, "wheel/odom", lambda m: odom.append((time.time() - t0, m.twist.twist.linear.x, m.twist.twist.angular.z)), 50)
n.create_subscription(Imu, "imu", lambda m: imu.append((time.time() - t0, m.angular_velocity.z)), 50)
sched = [(START + i * (RUN + PAUSE), v, w) for i, (v, w) in enumerate(RUNS)]
END = sched[-1][0] + RUN + PAUSE
def tick():
    t = time.time() - t0
    if t > 5 and not imu:
        print("ABORT: no telemetry from the ESP32"); raise SystemExit(1)
    if t < START: return
    v = w = 0.0
    for ts, vv, ww in sched:
        if ts <= t < ts + RUN: v, w = vv, ww
    m = TwistStamped(); m.header.stamp = n.get_clock().now().to_msg()
    m.twist.linear.x, m.twist.angular.z = float(v), float(w)
    pub.publish(m)
n.create_timer(0.05, tick)
while time.time() - t0 < END:
    rclpy.spin_once(n, timeout_sec=0.01)
path = log_path("spin")
with open(path, "w") as f:
    f.write("t,src,a,b\n")
    for x in odom: f.write("%.3f,odom,%.4f,%.4f\n" % x)
    for x in imu: f.write("%.3f,imu,%.4f,\n" % x)
mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
print("track used %.3f m | msgs odom %d imu %d" % (TRACK, len(odom), len(imu)))
print(" cmd v  cmd w | left m/s right m/s | enc w  | gyro w | eff. track")
best = []
for ts, v, w in sched:
    a, b = ts + 1.5, ts + RUN
    o = [x for x in odom if a < x[0] < b]; g = [x[1] for x in imu if a < x[0] < b]
    vx, we, wg = mean([x[1] for x in o]), mean([x[2] for x in o]), mean(g)
    tr = TRACK * we / wg if abs(wg) > 0.05 else float("nan")
    gm = max((abs(x) for x in g), default=0)
    if v == 0 and abs(w) >= 2.0 and not math.isnan(tr): best.append(tr)
    print(" %4.1f  %+5.1f  | %+6.3f   %+6.3f  | %+6.2f | %+6.2f%s | %.3f m" % (
        v, w, vx - we * TRACK / 2, vx + we * TRACK / 2, we, wg, " SAT" if gm > 4.2 else "", tr))
net = sum(g * (t2 - t1) for (t1, _), (t2, g) in zip(imu, imu[1:]))
print("net rotation over the run: %+.0f deg (large = one direction much weaker)" % math.degrees(net))
if best: print("EFFECTIVE TRACK at 2.0 rad/s (both directions): %.3f m  (%s)" % (mean(best), ", ".join("%.3f" % x for x in best)))
print("log:", path, "  (timeline: ./analyze_spin.py %s)" % path)
n.destroy_node(); rclpy.shutdown()
