#!/usr/bin/env python3
"""Pi load profiler for an exploration run (2026-12-21). Read-only: it never commands the rover.
Every 2 s: CPU % per ROS process and per thread (from /proc), load average, CPU temperature,
throttle flags, and the /scan and /odom rates plus the longest gap between two scans.
Start it after explore_start.sh (or mapping_start.sh):   ./load_profile.py [SECONDS=300]
Writes logs/load_<time>.csv (one row per sample and process), logs/load_<time>_threads.csv
(one row per sample and busy thread) and prints a summary at the end (Ctrl+C also ends it)."""
import os
import sys
import time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
STEP = 2.0
HZ = os.sysconf('SC_CLK_TCK')
NCPU = os.cpu_count()
NAMES = [('nav2_container', 'nav2'), ('slam_toolbox', 'slam'), ('ekf_node', 'ekf'),
         ('robot_state_publisher', 'rsp'), ('esp32_bridge', 'bridge'), ('x2_lidar', 'x2'),
         ('frontier_tad', 'frontier'), ('explore_coordinator', 'coordinator'),
         ('lifecycle_startup', 'startup'), ('explorer_relay', 'relay'), ('ros2 launch', 'launch'),
         ('ros2-daemon', 'daemon'), ('_ros2_daemon', 'daemon'), ('ros2 bag', 'bag'),
         ('load_profile', 'profiler'), ('freeze_watch', 'freeze_watch')]


def name_of(cmd):
    for key, short in NAMES:
        if key in cmd:
            return short
    return None


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ''


def ticks(stat):
    s = stat[stat.rfind(')') + 2:].split()       # fields after the command name
    return int(s[11]) + int(s[12]), s[0]           # utime + stime, state


def snapshot():
    """{(pid, name): ticks}, {(pid, tid, name, comm): (ticks, state)}"""
    procs, threads = {}, {}
    for p in os.listdir('/proc'):
        if not p.isdigit():
            continue
        cmd = read('/proc/%s/cmdline' % p).replace('\0', ' ')
        n = name_of(cmd)
        if not n:
            continue
        st = read('/proc/%s/stat' % p)
        if not st:
            continue
        procs[(p, n)] = ticks(st)[0]
        try:
            tids = os.listdir('/proc/%s/task' % p)
        except OSError:
            continue
        for t in tids:
            ts = read('/proc/%s/task/%s/stat' % (p, t))
            if ts:
                comm = read('/proc/%s/task/%s/comm' % (p, t)).strip()
                threads[(p, t, n, comm)] = ticks(ts)
    return procs, threads


def cpu_total():
    v = [int(x) for x in read('/proc/stat').split('\n')[0].split()[1:]]
    return sum(v), v[3] + v[4]                     # all, idle + iowait


def throttled():
    """Firmware throttle flags (0 = never under-voltage / throttled); vcgencmd needs root here."""
    return read('/sys/devices/platform/soc/soc:firmware/get_throttled').strip() or '-'


rclpy.init()
node = rclpy.create_node('load_profile')
arr = {'/scan': [], '/odom': []}
node.create_subscription(LaserScan, '/scan', lambda m: arr['/scan'].append(time.time()),
                         qos_profile_sensor_data)
node.create_subscription(Odometry, '/odom', lambda m: arr['/odom'].append(time.time()), 10)

here = os.path.dirname(os.path.abspath(__file__))
stamp = time.strftime('%Y%m%d_%H%M%S')
fp = open(os.path.join(here, 'logs', 'load_%s.csv' % stamp), 'w')
ft = open(os.path.join(here, 'logs', 'load_%s_threads.csv' % stamp), 'w')
fp.write('t,load1,cpu_busy_pct,temp_c,throttled,scan_hz,scan_max_gap_s,odom_hz,proc,pid,cpu_pct\n')
ft.write('t,proc,pid,tid,comm,state,cpu_pct\n')

P0, T0 = snapshot()
C0 = cpu_total()
t_start = last = time.time()
last_scan = None
rows, trows = [], []
try:
    while time.time() - t_start < DUR:
        rclpy.spin_once(node, timeout_sec=0.05)
        now = time.time()
        if now - last < STEP:
            continue
        dt = now - last
        last = now
        P1, T1 = snapshot()
        C1 = cpu_total()
        busy = 100.0 * (1 - (C1[1] - C0[1]) / max(1, C1[0] - C0[0]))
        load1 = float(read('/proc/loadavg').split()[0])
        temp = int(read('/sys/class/thermal/thermal_zone0/temp') or 0) / 1000.0
        thr = throttled()
        sc = [x for x in arr['/scan'] if x > now - dt]
        od = [x for x in arr['/odom'] if x > now - dt]
        gaps = [b - a for a, b in zip(([last_scan] if last_scan else []) + sc[:-1], sc)]
        if sc:
            last_scan = sc[-1]
        gap = max(gaps + ([now - last_scan] if last_scan else [dt]))
        arr['/scan'] = sc[-1:]
        arr['/odom'] = []
        t = now - t_start
        for k, v in P1.items():
            if k in P0:
                pct = 100.0 * (v - P0[k]) / HZ / dt
                fp.write('%.1f,%.2f,%.1f,%.1f,%s,%.2f,%.3f,%.2f,%s,%s,%.1f\n' % (
                    t, load1, busy, temp, thr, len(sc) / dt, gap, len(od) / dt, k[1], k[0], pct))
                rows.append((t, load1, busy, temp, thr, len(sc) / dt, gap, len(od) / dt, k[1], pct))
        for k, (v, state) in T1.items():
            if k in T0:
                pct = 100.0 * (v - T0[k][0]) / HZ / dt
                if pct >= 1.0 or state == 'D':
                    ft.write('%.1f,%s,%s,%s,%s,%s,%.1f\n' % (t, k[2], k[0], k[1], k[3], state, pct))
                    trows.append((k[2], k[3], pct))
        fp.flush()
        ft.flush()
        print('%5.0f s  load %5.2f  cpu %3.0f %%  %4.1f C  thr %s  scan %4.1f Hz gap %.2f s  odom %4.1f Hz  '
              'nav2 %3.0f slam %3.0f x2 %3.0f' % (
                  t, load1, busy, temp, thr, len(sc) / dt, gap, len(od) / dt,
                  sum(r[9] for r in rows if r[0] == t and r[8] == 'nav2'),
                  sum(r[9] for r in rows if r[0] == t and r[8] == 'slam'),
                  sum(r[9] for r in rows if r[0] == t and r[8] == 'x2')), flush=True)
        P0, T0, C0 = P1, T1, C1
except KeyboardInterrupt:
    pass
fp.close()
ft.close()


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else 0.0


ts = sorted({r[0] for r in rows})
if not ts:
    print('no samples (nothing running?)')
    sys.exit(0)
per = {}
for r in rows:
    per.setdefault(r[8], {}).setdefault(r[0], 0.0)
    per[r[8]][r[0]] += r[9]
one = {r[0]: r for r in rows}
L = [one[t][1] for t in ts]
B = [one[t][2] for t in ts]
S = [one[t][5] for t in ts]
G = [one[t][6] for t in ts]
print('\n==== LOAD PROFILE  %d samples over %.0f s  (%d cores; 100 %% = one core)' % (len(ts), ts[-1], NCPU))
print('load1 mean %.2f max %.2f | whole CPU busy mean %.0f %% p95 %.0f %% | temp max %.1f C | throttled %s'
      % (sum(L) / len(L), max(L), sum(B) / len(B), pct(B, .95), max(one[t][3] for t in ts),
         sorted({one[t][4] for t in ts})))
print('/scan mean %.1f Hz, min %.1f Hz, max gap %.2f s, gaps > 0.3 s in %d samples | /odom mean %.1f Hz'
      % (sum(S) / len(S), min(S), max(G), sum(g > 0.3 for g in G),
         sum(one[t][7] for t in ts) / len(ts)))
print('%-13s %7s %7s %7s' % ('process', 'mean %', 'p95 %', 'max %'))
for n, d in sorted(per.items(), key=lambda kv: -sum(kv[1].values()) / len(ts)):
    v = [d.get(t, 0.0) for t in ts]
    print('%-13s %7.1f %7.1f %7.1f' % (n, sum(v) / len(v), pct(v, .95), max(v)))
th = {}
for n, c, p in trows:
    th.setdefault((n, c), []).append(p)
print('top threads (mean % over the whole run):')
for (n, c), v in sorted(th.items(), key=lambda kv: -sum(kv[1]))[:15]:
    print('  %-12s %-16s %6.1f' % (n, c, sum(v) / len(ts)))
print('logs: logs/load_%s.csv, logs/load_%s_threads.csv' % (stamp, stamp))
