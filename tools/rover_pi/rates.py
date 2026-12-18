#!/usr/bin/env python3
"""Topic rates without the ros2 CLI (its `topic hz` can hang in scripts).
Usage: ./rates.py SECONDS /topic:Type ...   Type = Odometry | Imu | LaserScan"""
import sys, time, rclpy
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import Odometry
from sensor_msgs.msg import Imu, LaserScan
T = {'Odometry': Odometry, 'Imu': Imu, 'LaserScan': LaserScan}
sec = float(sys.argv[1]); topics = [a.split(':') for a in sys.argv[2:]]
rclpy.init(); n = rclpy.create_node('rates'); C = {t: [] for t, _ in topics}
for t, ty in topics:
    n.create_subscription(T[ty], t, lambda m, t=t: C[t].append(time.time()), qos_profile_sensor_data)
t0 = time.time()
while time.time() - t0 < sec: rclpy.spin_once(n, timeout_sec=0.05)
for t, _ in topics:
    v = C[t][1:] and (len(C[t]) - 1) / (C[t][-1] - C[t][0])
    print('%-12s %6.2f Hz (%d msgs)' % (t, v or 0.0, len(C[t])))
