#!/usr/bin/env python3
"""Drive diagnostics of an autonomous run bag (explore_start.sh BAG=1), on the laptop:
    python3 analyze_explore_bag.py BAG_DIR [--bin 0.5]
Per time bin: Nav2 command (v, w), side targets after shaping + applied PWM (/esp32/drive),
wheel speeds from /joint_states (LF LR RF RR), gyro yaw rate, and the ESP32 events (/rosout).
Ends with a summary: time spent commanding spins / arcs / straight, and how much the rover
actually turned versus what was commanded."""
import argparse
import math
from collections import defaultdict

import rosbag2_py
from rclpy.serialization import deserialize_message
from rosidl_runtime_py.utilities import get_message

R = 0.03285            # effective wheel radius (robot.yaml)
WHEELS = ['left_front_wheel_joint', 'left_rear_wheel_joint', 'right_front_wheel_joint', 'right_rear_wheel_joint']


def read(path):
    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=path, storage_id='mcap'),
                rosbag2_py.ConverterOptions('', ''))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    while reader.has_next():
        topic, data, t = reader.read_next()
        yield topic, deserialize_message(data, get_message(types[topic])), t * 1e-9


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('bag')
    ap.add_argument('--bin', type=float, default=0.5)
    a = ap.parse_args()
    rows = defaultdict(lambda: defaultdict(list))
    events, prev_js, t0 = [], None, None
    for topic, m, t in read(a.bag):
        t0 = t if t0 is None else t0
        b = int((t - t0) / a.bin)
        r = rows[b]
        if topic == '/cmd_vel':
            r['v'].append(m.twist.linear.x); r['w'].append(m.twist.angular.z)
        elif topic == '/esp32/drive':
            for k, v in zip(['tL', 'tR', 'pL', 'pR'], m.data):
                r[k].append(v)
        elif topic == '/imu':
            r['gz'].append(m.angular_velocity.z)
        elif topic == '/joint_states':
            pos = dict(zip(m.name, m.position))
            ts = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
            if prev_js and ts > prev_js[0]:
                dt = ts - prev_js[0]
                for w in WHEELS:
                    if w in pos and w in prev_js[1]:
                        r[w].append((pos[w] - prev_js[1][w]) * R / dt)
            prev_js = (ts, pos)
        elif topic == '/rosout' and m.name in ('esp32_bridge', 'controller_server', 'behavior_server',
                                                'explore_coordinator'):
            if any(k in m.msg for k in ('FAULT', 're-kick', 'progress', 'Running', 'Sending goal',
                                        'completed', 'gave up', 'Reached')):
                events.append((t - t0, m.name, m.msg))

    mean = lambda x: sum(x) / len(x) if x else float('nan')
    print(f"{'t':>5} {'v':>6} {'w':>6} | {'tgtL':>6} {'tgtR':>6} {'pwmL':>5} {'pwmR':>5} | "
          f"{'LF':>6} {'LR':>6} {'RF':>6} {'RR':>6} | {'gyro':>6}")
    ev = iter(sorted(events)); nxt = next(ev, None)
    stats = defaultdict(lambda: [0.0, 0.0, 0.0])   # kind -> [s, commanded rad, actual rad]
    for b in sorted(rows):
        r, tb = rows[b], b * a.bin
        while nxt and nxt[0] < tb + a.bin:
            print(f'      >> {nxt[0]:6.1f} s {nxt[1]}: {nxt[2][:110]}'); nxt = next(ev, None)
        v, w = mean(r['v']), mean(r['w'])
        print(f"{tb:5.1f} {v:6.3f} {w:6.2f} | {mean(r['tL']):6.3f} {mean(r['tR']):6.3f} "
              f"{mean(r['pL']):5.0f} {mean(r['pR']):5.0f} | "
              + ' '.join(f'{mean(r[x]):6.3f}' for x in WHEELS) + f" | {mean(r['gz']):6.2f}")
        if not math.isnan(w) and r['gz']:
            kind = ('stop' if abs(v) < 0.02 and abs(w) < 0.05 else 'spin' if abs(v) < 0.05
                    else 'arc' if abs(w) > 0.15 else 'straight')
            s = stats[kind]
            s[0] += a.bin; s[1] += w * a.bin; s[2] += mean(r['gz']) * a.bin
    print('\nkind       time_s  cmd_turn_deg  actual_turn_deg')
    for k, (s, c, g) in stats.items():
        print(f'{k:9} {s:7.1f} {math.degrees(c):13.0f} {math.degrees(g):16.0f}')


if __name__ == '__main__':
    main()
