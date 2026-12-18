#!/usr/bin/env python3
"""Merge the receiver's per-second metrics rows with the Pi's per-second distance rows (by timestamp).
Usage: merge_distance.py METRICS.csv DISTANCE.csv T_START T_STOP OUT.csv [RAW_EVENTS.csv]
Takes the metrics rows with T_START <= timestamp <= T_STOP + 2, adds the distance columns of the distance
row closest in time (within 1.0 s; blank if none). Both clocks are chrony-synced over the mesh.
With RAW_EVENTS (raw_mesh_event_logger CSV) also map_gap_s = time between the last two map arrivals at or
before that row (receive times; duplicates ignored). It only changes when a new map arrives, so a link
outage shows up as one large gap when the link comes back."""
import bisect, csv, statistics, sys

metrics, dist, t0, t1, out = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
raw = sys.argv[6] if len(sys.argv) > 6 else ''
DCOLS = ['odom_dist_m', 'path_m', 'slam_dist_m', 'speed_mps', 'odom_x', 'odom_y', 'slam_x', 'slam_y']
with open(metrics) as f:
    r = csv.DictReader(f)
    mcols = r.fieldnames
    rows = [x for x in r if t0 <= float(x['timestamp']) <= t1 + 2.0]
try:
    with open(dist) as f:
        d = list(csv.DictReader(f))
except FileNotFoundError:
    d = []
dt = [float(x['timestamp']) for x in d]
hit = 0
for x in rows:
    t = float(x['timestamp'])
    i = bisect.bisect_left(dt, t)
    best = min((j for j in (i - 1, i) if 0 <= j < len(dt)), key=lambda j: abs(dt[j] - t), default=None)
    ok = best is not None and abs(dt[best] - t) <= 1.0
    hit += ok
    for c in DCOLS:
        x[c] = d[best][c] if ok else ''
# map gap: time between consecutive map arrivals (raw logger = single-threaded, accurate receive times)
maps = []
if raw:
    try:
        with open(raw) as f:
            maps = sorted(float(e['recv_time']) for e in csv.DictReader(f)
                          if e['event_type'] == 'MAP' and e.get('is_duplicate') != 'True'
                          and t0 - 120 <= float(e['recv_time']) <= t1 + 5)
    except (FileNotFoundError, KeyError, ValueError):
        maps = []
gaps = 0
for x in rows:
    i = bisect.bisect_right(maps, float(x['timestamp']))       # arrivals at or before this row
    x['map_gap_s'] = '%.2f' % (maps[i - 1] - maps[i - 2]) if i >= 2 else ''
    gaps += x['map_gap_s'] != ''
extra = ['map_gap_s'] if raw else []
with open(out, 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=mcols + DCOLS + extra, extrasaction='ignore')
    w.writeheader()
    w.writerows(rows)
print('MERGED: %d metrics rows (%d with distance, %d with map gap), %d distance rows, %d map arrivals -> %s'
      % (len(rows), hit, gaps, len(d), len(maps), out))


def num(c):
    return [float(x[c]) for x in rows if x.get(c) not in ('', None, 'None', 'null')]


for c in ('pdr_percent', 'latency_avg_ms', 'throughput_kbytes_per_sec', 'tq', 'map_gap_s', 'odom_dist_m', 'slam_dist_m', 'path_m'):
    v = num(c)
    if v:
        print('  %-26s min %8.2f  mean %8.2f  max %8.2f' % (c, min(v), statistics.mean(v), max(v)))
