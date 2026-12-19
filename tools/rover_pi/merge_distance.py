#!/usr/bin/env python3
"""Merge the receiver's per-second metrics rows with the Pi's per-second distance rows (by timestamp).
Usage: merge_distance.py METRICS.csv DISTANCE.csv T_START T_STOP OUT.csv [RAW_EVENTS.csv]
Takes the metrics rows with T_START <= timestamp <= T_STOP + 2, adds the distance columns of the distance
row closest in time (within 1.0 s; blank if none). Both clocks are chrony-synced over the mesh.
With RAW_EVENTS (raw_mesh_event_logger CSV) also map_gap_s = time between the last two map arrivals at or
before that row (receive times; duplicates ignored). It only changes when a new map arrives, so a link
outage shows up as one large gap when the link comes back."""
import bisect, csv, json, math, os, statistics, sys
import comm_score as cs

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
# COMM QUALITY per row (comm_score.py): S terms + Q for every weight set. The map gap of a row is the
# gap it is in (the last completed one, or the open one since the last map if longer); a row with
# no map latency in its window keeps the last known one.
last_ml = math.nan
for x in rows:
    t = float(x['timestamp'])
    ml = cs.f(x.get('map_latency_avg_ms'))
    last_ml = ml if not math.isnan(ml) else last_ml
    i = bisect.bisect_right(maps, t)
    gap = max(cs.f(x.get('map_gap_s')) if x.get('map_gap_s') else 0.0, t - maps[i - 1]) if i >= 1 else math.nan
    s = cs.row_terms(x.get('tf_latency_avg_ms'), x.get('tf_pdr_percent'), last_ml, gap)
    for c, v in zip(cs.CRITERIA, s):
        x['s_' + c] = '%.3f' % v
    for n in cs.WEIGHTS:
        x['q_' + n] = '%.3f' % cs.q(s, n)
extra += ['s_' + c for c in cs.CRITERIA] + ['q_' + n for n in cs.WEIGHTS]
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

# COMM QUALITY of the whole recording -> printed, OUT_score.txt, and one row in comm_scores.csv next to OUT
if rows:
    if not maps:   # no raw log: map arrivals to 1 s from map_active
        maps = [float(x['timestamp']) for x in rows if x.get('map_active') == '1']
    sc = cs.run_scores(rows, maps, t0, min(t1, float(rows[-1]['timestamp'])))
    txt = cs.report(sc)
    print(txt)
    with open(os.path.splitext(out)[0] + '_score.txt', 'w') as fh:
        fh.write(txt + '\n' + json.dumps(sc, indent=1) + '\n')
    summ = os.path.join(os.path.dirname(os.path.abspath(out)), 'comm_scores.csv')
    new = not os.path.exists(summ)
    with open(summ, 'a', newline='') as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(['recording', 'start', 'duration_s', 'rows', 'tf_lat_med_ms', 'tf_pdr_mean', 'map_lat_med_ms',
                        'maps', 'k_max'] + ['s_' + c for c in cs.CRITERIA] + ['q_' + n for n in cs.WEIGHTS])
        w.writerow([os.path.basename(out), rows[0].get('datetime', ''), '%.0f' % (t1 - t0), len(rows)]
                   + ['%.1f' % sc[k] for k in ('tf_lat_med_ms', 'tf_pdr_mean', 'map_lat_med_ms')]
                   + [sc['maps'], sc['k_max']] + ['%.3f' % sc['S'][c] for c in cs.CRITERIA]
                   + ['%.3f' % sc['Q'][n] for n in cs.WEIGHTS])
    print('score -> %s_score.txt, %s' % (os.path.splitext(out)[0], summ))
