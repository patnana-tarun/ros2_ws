#!/usr/bin/env python3
"""DISTANCE LOGGER (runs on the Pi, next to SLAM): one CSV row per second, written LOCALLY on the Pi so it
adds no traffic to the mesh being measured. The laptop merges it with the receiver's metrics CSV by
timestamp (mesh_collect.sh stop).

Columns (distances in m, relative to the LAPTOP position = the rover's pose when logging starts + offset):
  timestamp            unix time (Pi clock, chrony-synced to the laptop over the mesh)
  datetime             same, readable
  odom_x, odom_y       EKF /odom (encoders + gyro), start frame
  odom_dist_m          straight-line distance rover -> laptop from /odom
  path_m               metres actually driven (sum of /wheel/odom steps = encoders)
  slam_x, slam_y       SLAM pose (map -> base_footprint), start frame
  slam_dist_m          straight-line distance rover -> laptop from SLAM (corrects wheel slip; blank if no map yet)
  speed_mps            /wheel/odom forward speed
Usage: distance_logger.py [OUT.csv] [--laptop-at X,Y]   (X,Y of the laptop in the rover's start frame:
x forward, y left; default 0,0 = rover starts next to the laptop). Stop with SIGTERM / Ctrl+C."""
import csv, math, os, signal, sys, time
from datetime import datetime
import rclpy, tf2_ros
from nav_msgs.msg import Odometry

args = [a for a in sys.argv[1:] if not a.startswith('--')]
OUT = args[0] if args else os.path.expanduser('~/rover_tests/logs/distance_%s.csv' % time.strftime('%Y%m%d_%H%M%S'))
LX, LY = 0.0, 0.0
if '--laptop-at' in sys.argv:
    LX, LY = (float(v) for v in sys.argv[sys.argv.index('--laptop-at') + 1].split(','))
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))

rclpy.init()
n = rclpy.create_node('distance_logger')
tfb = tf2_ros.Buffer()
tf2_ros.TransformListener(tfb, n)
st = {'odom': None, 'w': None, 'path': 0.0, 'v': 0.0, 'o0': None, 's0': None}


def on_odom(m):
    p = m.pose.pose
    st['odom'] = (p.position.x, p.position.y, 2 * math.atan2(p.orientation.z, p.orientation.w))


def on_wheel(m):
    p = m.pose.pose.position
    if st['w'] is not None:
        st['path'] += math.hypot(p.x - st['w'][0], p.y - st['w'][1])
    st['w'] = (p.x, p.y)
    st['v'] = m.twist.twist.linear.x


n.create_subscription(Odometry, 'odom', on_odom, 20)
n.create_subscription(Odometry, 'wheel/odom', on_wheel, 50)


def rel(pose, origin):
    """pose in the frame of origin (x forward, y left at the start)."""
    dx, dy = pose[0] - origin[0], pose[1] - origin[1]
    c, s = math.cos(-origin[2]), math.sin(-origin[2])
    return c * dx - s * dy, s * dx + c * dy


def slam_pose():
    try:
        t = tfb.lookup_transform('map', 'base_footprint', rclpy.time.Time()).transform
        return t.translation.x, t.translation.y, 2 * math.atan2(t.rotation.z, t.rotation.w)
    except Exception:                                  # noqa: BLE001 - no map yet
        return None


os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
f = open(OUT, 'w', newline='')
w = csv.writer(f)
w.writerow(['timestamp', 'datetime', 'odom_x', 'odom_y', 'odom_dist_m', 'path_m',
            'slam_x', 'slam_y', 'slam_dist_m', 'speed_mps'])
print('distance logger -> %s (laptop at %.2f, %.2f in the start frame)' % (OUT, LX, LY), flush=True)
nxt = math.floor(time.time()) + 1.0
rows = 0
try:
    while rclpy.ok():
        rclpy.spin_once(n, timeout_sec=0.02)
        if st['o0'] is None and st['odom'] is not None:
            st['o0'] = st['odom']; st['path'] = 0.0          # start point = pose when logging starts
        if st['s0'] is None:
            sp = slam_pose()
            if sp is not None:
                st['s0'] = sp
        now = time.time()
        if now < nxt or st['o0'] is None:
            continue
        nxt = math.floor(now) + 1.0                         # one row per wall-clock second
        ox, oy = rel(st['odom'], st['o0'])
        sp = slam_pose()
        sx = sy = sd = ''
        if sp is not None and st['s0'] is not None:
            sx, sy = rel(sp, st['s0'])
            sd = '%.3f' % math.hypot(sx - LX, sy - LY)
            sx, sy = '%.3f' % sx, '%.3f' % sy
        w.writerow(['%.3f' % now, datetime.fromtimestamp(now).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
                    '%.3f' % ox, '%.3f' % oy, '%.3f' % math.hypot(ox - LX, oy - LY), '%.3f' % st['path'],
                    sx, sy, sd, '%.3f' % st['v']])
        f.flush()
        rows += 1
except (KeyboardInterrupt, SystemExit):
    pass
finally:
    f.close()
    print('distance logger stopped: %d rows in %s' % (rows, OUT), flush=True)
