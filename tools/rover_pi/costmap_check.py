#!/usr/bin/env python3
"""Local costmap around the rover in an autonomous-run bag (explore_start.sh BAG=1, 2026-12-18+):
    python3 costmap_check.py BAG [--png OUT_PREFIX]
Per costmap frame: max cost under the published footprint and in a 10 cm ring, lethal cells within
0.3 m, and the controller command (/cmd_vel_nav) at that time. --png saves the frames where the
footprint itself is in lethal/inscribed cost (red = lethal, orange = inscribed, blue = footprint)."""
import argparse, bisect, math, sys
sys.path.insert(0, __import__('os').path.dirname(__file__))
from analyze_explore_bag import read

def inside(px, py, poly):
    c = False
    for i in range(len(poly)):
        x1, y1 = poly[i]; x2, y2 = poly[i - 1]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            c = not c
    return c

ap = argparse.ArgumentParser(); ap.add_argument('bag'); ap.add_argument('--png'); a = ap.parse_args()
maps, fps, cmds, t0 = [], [], [], None
for topic, m, t in read(a.bag):
    t0 = t if t0 is None else t0
    if topic == '/local_costmap/costmap': maps.append((t - t0, m))
    elif topic == '/local_costmap/published_footprint': fps.append((t - t0, [(p.x, p.y) for p in m.polygon.points]))
    elif topic == '/cmd_vel_nav': cmds.append((t - t0, m.twist.linear.x, m.twist.angular.z))
ft = [f[0] for f in fps]; ct = [c[0] for c in cmds]
print('   t  fp_max ring_max lethal<0.3m | cmd v     w')
bad = 0
for t, m in maps:
    i = bisect.bisect_right(ft, t) - 1
    if i < 0: continue
    poly = fps[i][1]; info = m.info; res = info.resolution; ox, oy = info.origin.position.x, info.origin.position.y
    cx = sum(p[0] for p in poly) / len(poly); cy = sum(p[1] for p in poly) / len(poly)
    big = [(cx + (x - cx) * (1 + 0.1 / 0.13), cy + (y - cy) * (1 + 0.1 / 0.13)) for x, y in poly]
    fpm = ringm = leth = 0
    for j in range(info.height):
        for k in range(info.width):
            v = m.data[j * info.width + k]
            if v <= 0: continue
            x = ox + (k + 0.5) * res; y = oy + (j + 0.5) * res
            if inside(x, y, poly): fpm = max(fpm, v)
            elif inside(x, y, big): ringm = max(ringm, v)
            if v >= 99 and math.hypot(x - cx, y - cy) < 0.3: leth += 1
    c = cmds[bisect.bisect_right(ct, t) - 1] if ct and t >= ct[0] else (0, float('nan'), float('nan'))
    flag = ' <== footprint in collision' if fpm >= 99 else ''
    bad += fpm >= 99
    print(f'{t:5.1f} {fpm:6d} {ringm:8d} {leth:10d}  | {c[1]:6.3f} {c[2]:6.3f}{flag}')
print(f'{bad} of {len(maps)} frames with lethal/inscribed cost inside the footprint')
