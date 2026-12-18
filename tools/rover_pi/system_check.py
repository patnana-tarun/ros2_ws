#!/usr/bin/env python3
"""Checks the running mapping stack (started by ./system_check.sh) and prints a PASS/FAIL table.
  C  nodes, rates, TF chain, gyro calibration, /map, scan front/left
  D  real ESP32 USB drop (unbind/bind, the ESP32 stays powered): ready -> false, X2 off, re-calibration,
     ready -> true, /scan back, odom does not jump, SLAM alive        (skipped with usb_dev = none)
  E  soak: /scan gaps, ready flaps, load, temperature, under-voltage, FAULT lines
Usage: system_check.py SOAK_S LAUNCH_LOG USB_DEV(e.g. 1-1.1 | none)"""
import math, os, subprocess, sys, time
import rclpy, tf2_ros
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
from nav_msgs.msg import OccupancyGrid, Odometry
from sensor_msgs.msg import Imu, LaserScan
from std_msgs.msg import Bool

SOAK, LOG, USB = float(sys.argv[1]), sys.argv[2], sys.argv[3]
UV = '/sys/class/hwmon/hwmon1/in0_lcrit_alarm'
TEMP = '/sys/class/hwmon/hwmon0/temp1_input'
NODES = ['robot_state_publisher', 'esp32_bridge', 'ekf_filter_node', 'x2_lidar', 'slam_toolbox']
results = []


def report(name, ok, detail):
    results.append((name, ok, detail))
    print('[%s] %s - %s' % ('PASS' if ok else 'FAIL', name, detail), flush=True)


def rd(p):
    try:
        return open(p).read().strip()
    except OSError:
        return '?'


def log_count(text):
    try:
        return open(LOG, errors='replace').read().count(text)
    except OSError:
        return 0


rclpy.init()
n = rclpy.create_node('system_check')
T = {k: [] for k in ('/scan', '/wheel/odom', '/imu', '/odom', '/map')}
ready = []                                       # (time, value)
odom = [None]
mapmsg = [None]
latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     reliability=ReliabilityPolicy.RELIABLE)
n.create_subscription(LaserScan, 'scan', lambda m: T['/scan'].append(time.time()), qos_profile_sensor_data)
n.create_subscription(Odometry, 'wheel/odom', lambda m: T['/wheel/odom'].append(time.time()), 50)
n.create_subscription(Imu, 'imu', lambda m: T['/imu'].append(time.time()), 50)


def on_odom(m):
    T['/odom'].append(time.time())
    q = m.pose.pose.orientation
    odom[0] = (m.pose.pose.position.x, m.pose.pose.position.y, math.degrees(2 * math.atan2(q.z, q.w)))


n.create_subscription(Odometry, 'odom', on_odom, 50)
n.create_subscription(OccupancyGrid, 'map', lambda m: (T['/map'].append(time.time()), mapmsg.__setitem__(0, m)), latched)
n.create_subscription(Bool, 'esp32/ready', lambda m: ready.append((time.time(), m.data)), latched)
tfb = tf2_ros.Buffer()
tf2_ros.TransformListener(tfb, n)


def spin(sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        rclpy.spin_once(n, timeout_sec=0.02)


def rate(topic, t0, t1):
    s = [t for t in T[topic] if t0 <= t <= t1]
    return (len(s) - 1) / (s[-1] - s[0]) if len(s) > 2 else 0.0


def max_gap(topic, t0, t1):
    s = [t0] + [t for t in T[topic] if t0 <= t <= t1] + [t1]
    return max(b - a for a, b in zip(s, s[1:]))


def ready_now():
    return ready[-1][1] if ready else None


# ---------------------------------------------------------------- C. stack
print('== C. stack', flush=True)
spin(12)
t1 = time.time(); t0 = t1 - 8
names = [nm for nm, ns in n.get_node_names_and_namespaces()]
counts = {k: names.count(k) for k in NODES}
report('nodes once each', all(v == 1 for v in counts.values()), ', '.join('%s %d' % kv for kv in counts.items()))
for topic, lo, hi in (('/scan', 10, 13), ('/wheel/odom', 45, 55), ('/imu', 45, 55), ('/odom', 27, 33)):
    r = rate(topic, t0, t1)
    report('%s rate' % topic, lo <= r <= hi, '%.2f Hz (want %d-%d)' % (r, lo, hi))
report('/map received', mapmsg[0] is not None,
       '%dx%d cells at %.2f m' % (mapmsg[0].info.width, mapmsg[0].info.height, mapmsg[0].info.resolution)
       if mapmsg[0] else 'no /map')
chain = {}
for p, c in (('map', 'odom'), ('odom', 'base_footprint'), ('base_footprint', 'laser_frame'), ('map', 'laser_frame')):
    try:
        v = tfb.lookup_transform(p, c, rclpy.time.Time()).transform.translation
        chain['%s->%s' % (p, c)] = '(%.3f %.3f %.3f)' % (v.x, v.y, v.z)
    except Exception as e:                          # noqa: BLE001
        chain['%s->%s' % (p, c)] = 'MISSING'
report('TF map->odom->base_footprint->laser_frame', 'MISSING' not in chain.values(),
       ', '.join('%s %s' % kv for kv in chain.items()))
bias, rej = log_count('gyro bias'), log_count('calibration REJECTED')
report('gyro calibration at start', bias >= 1 and log_count('NOT calibrated') == 0,
       '%d accepted, %d rejected (retried)' % (bias, rej))
report('esp32/ready', ready_now() is True, 'now %s' % ready_now())

# ---------------------------------------------------------------- D. USB drop
if USB != 'none':
    print('== D. real ESP32 USB drop (%s unbind 2 s, bind)' % USB, flush=True)
    spin(2)
    p0 = odom[0]; ready_mark = len(ready); bias0 = log_count('gyro bias')
    tu = time.time()
    r1 = subprocess.run(['sudo', '-n', 'sh', '-c', 'echo %s > /sys/bus/usb/drivers/usb/unbind' % USB])
    spin(2.0)
    tb = time.time()
    r2 = subprocess.run(['sudo', '-n', 'sh', '-c', 'echo %s > /sys/bus/usb/drivers/usb/bind' % USB])
    if r1.returncode or r2.returncode:
        report('USB unbind/bind', False, 'sudo/echo failed (rc %d / %d)' % (r1.returncode, r2.returncode))
    t_end = time.time() + 30
    while time.time() < t_end:
        spin(0.2)
        ev = ready[ready_mark:]
        back = [t for t, v in ev if v]
        if back and time.time() - back[0] > 6:
            break
    ev = ready[ready_mark:]
    off = [t for t, v in ev if not v]
    on = [t for t, v in ev if v and off and t > off[0]]
    report('ready -> false after the drop', bool(off) and off[0] - tu < 1.5,
           '%.2f s after unbind' % (off[0] - tu) if off else 'never went false')
    if off and on:
        scans_paused = [t for t in T['/scan'] if off[0] + 1.5 < t < on[0]]
        report('X2 paused (no /scan) while not ready', not scans_paused,
               '%d scans between ready=false+1.5 s and ready=true (%.1f s down)' % (len(scans_paused), on[0] - off[0]))
        report('ready -> true again', True, '%.1f s after bind' % (on[0] - tb))
        sb = [t for t in T['/scan'] if t > on[0]]
        report('/scan resumes', bool(sb) and sb[0] - on[0] < 5,
               '%.1f s after ready' % (sb[0] - on[0]) if sb else 'no scan after ready')
    else:
        report('ready -> true again', False, 'events %s' % [(round(t - tu, 2), v) for t, v in ev])
    nb = log_count('gyro bias') - bias0
    report('gyro re-calibrated after the drop', nb >= 1 and log_count('NOT calibrated') == 0,
           '%d new "gyro bias" line(s), %d REJECTED total (retried)' % (nb, log_count('calibration REJECTED')))
    p1 = odom[0]
    if p0 and p1:
        dxy = math.hypot(p1[0] - p0[0], p1[1] - p0[1]); dyaw = (p1[2] - p0[2] + 180) % 360 - 180
        report('odom does not jump over the drop', dxy < 0.02 and abs(dyaw) < 2,
               'moved %.3f m, yaw %+.2f deg' % (dxy, dyaw))
    m_before = len(T['/map']); spin(7)
    report('SLAM alive after the drop', len(T['/map']) > m_before, '%d /map in 7 s' % (len(T['/map']) - m_before))

# ---------------------------------------------------------------- E. soak
print('== E. soak %.0f s' % SOAK, flush=True)
ts = time.time(); flaps0 = len(ready); uvmax = 0; tmax = 0; loads = []; fault0 = log_count('FAULT')
p0 = odom[0]
while time.time() - ts < SOAK:
    spin(10)
    u = rd(UV); uvmax = max(uvmax, int(u) if u.isdigit() else 9)
    tc = int(rd(TEMP)) / 1000 if rd(TEMP).isdigit() else 0; tmax = max(tmax, tc)
    la = float(rd('/proc/loadavg').split()[0]); loads.append(la)
    el = time.time() - ts
    print('  %3.0f s | scan %.1f Hz | under-voltage %s | load %.2f | %.0f C' % (el, rate('/scan', time.time() - 10, time.time()), u, la, tc), flush=True)
te = time.time()
gap = max_gap('/scan', ts, te)
report('/scan steady in soak', gap < 0.5 and rate('/scan', ts, te) > 10, '%.2f Hz, longest gap %.2f s' % (rate('/scan', ts, te), gap))
report('no ready flaps in soak', len(ready) == flaps0, '%d ready changes' % (len(ready) - flaps0))
report('no under-voltage', uvmax == 0, 'alarm max %d' % uvmax)
report('temperature', tmax < 80, 'max %.0f C (Pi throttles at ~80 C)' % tmax)
report('CPU load', max(loads) < 3.5, 'load avg max %.2f of 4 cores' % max(loads))
report('no ESP32 FAULT', log_count('FAULT') == fault0, '%d new' % (log_count('FAULT') - fault0))
p1 = odom[0]
if p0 and p1:
    dyaw = (p1[2] - p0[2] + 180) % 360 - 180
    report('yaw drift at rest', abs(dyaw) / (SOAK / 60) < 1.0, '%+.2f deg in %.0f s' % (dyaw, SOAK))

fails = [r for r in results if not r[1]]
print('\nSYSTEM CHECK: %d passed, %d failed' % (len(results) - len(fails), len(fails)))
for name, ok, detail in fails:
    print('  FAIL %s - %s' % (name, detail))
n.destroy_node(); rclpy.shutdown()
sys.exit(1 if fails else 0)
