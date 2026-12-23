#!/usr/bin/env python3
"""Merge the receiver's per-second metrics rows with the Pi's per-second distance rows (by timestamp).
Usage: merge_distance.py METRICS.csv DISTANCE.csv T_START T_STOP OUT.csv [MAP_ARRIVALS]
Takes the metrics rows with T_START <= timestamp <= T_STOP + 2, adds the distance columns of the distance
row closest in time (within 1.0 s; blank if none). Both clocks are chrony-synced over the mesh.
MAP_ARRIVALS = the receiver's black-box log (tf_blackbox_hops.log, its [MESH_RX] map lines: the same maps as
its map_active / map latency and the live view; used since 2026-12-19) or the raw_mesh_event_logger CSV
(the old source: a separate subscriber that can lose other maps than the receiver).
map_gap_s (2026-12-19, user's definition: time between consecutive map arrivals) = the gap the row is in:
  a map arrived in the row's last 1 s (map_active) -> the completed gap, that arrival minus the one before;
  otherwise the open gap so far = row time minus the last arrival, which grows every second while no map
  arrives (an outage counts up 1, 2, ... 59 s and the row where the map comes back shows the full gap).
Before 2026-12-19 it was the gap between the last two arrivals: it only changed when a map arrived.
On-time PDR columns (2026-12-22, ontime_pdr.py): late = lost for its window; added when MAP_ARRIVALS is the black-box log."""
import bisect, csv, json, math, os, re, statistics, sys
import comm_score as cs
import ontime_pdr
import comm_quality as cq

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
            if raw.endswith('.log'):     # receiver black-box log: '[MESH_RX] map seq=.. recv_time=..'
                maps = [float(m.group(1)) for line in f if '[MESH_RX] map ' in line
                        for m in [re.search(r'recv_time=([\d.]+)', line)] if m]
            else:                        # raw_mesh_event_logger CSV
                maps = [float(e['recv_time']) for e in csv.DictReader(f)
                        if e['event_type'] == 'MAP' and e.get('is_duplicate') != 'True']
        maps = sorted(t for t in maps if t0 - 120 <= t <= t1 + 5)
    except (FileNotFoundError, KeyError, ValueError):
        maps = []


def gap_at(t):
    """Gap (s) the moment t is in, see the docstring; nan before the first arrival."""
    i = bisect.bisect_right(maps, t)                       # arrivals at or before t
    if i == 0:
        return math.nan
    if t - maps[i - 1] < 1.0 and i >= 2:                   # a map arrived in this row's second
        return maps[i - 1] - maps[i - 2]
    return t - maps[i - 1]


gaps = 0
for x in rows:
    g = gap_at(float(x['timestamp']))
    x['map_gap_s'] = '' if math.isnan(g) else '%.2f' % g
    gaps += x['map_gap_s'] != ''
extra = ['map_gap_s'] if raw else []
# ON-TIME PDR (ontime_pdr.py, 2026-12-22): a message counts only if it arrived inside its window
if raw.endswith('.log') and ontime_pdr.add_columns(rows, raw):
    extra += ontime_pdr.COLS
# QUALITY v2 (comm_quality.py, 2026-12-22): the values the live monitor shows, second by second
V2 = ['v2_source', 'v2_map_age_s', 'v2_map_lat_ms', 'v2_tf_pdr_ot', 'v2_tf_lat_p95_ms'] + \
     ['v2_s_' + c for c in cq.CRITERIA] + ['v2_q_' + n for n in cq.WEIGHTS] + ['v2_level']
v2rows = []
if raw.endswith('.log') and rows:
    v2rows = cq.replay(raw, 0, 0, times=[float(x['timestamp']) for x in rows])
    wst = cq.WarningState()
    for x, r in zip(rows, v2rows):
        x['v2_source'] = r['source']
        for a, b in (('map_age_s', '%.2f'), ('map_lat_ms', '%.1f'), ('tf_pdr_ot', '%.2f'), ('tf_lat_p95_ms', '%.1f')):
            x['v2_' + a] = b % r[a] if r[a] is not None else ''
        for c in cq.CRITERIA:
            x['v2_s_' + c] = '%.3f' % r['s_' + c]
        for n in cq.WEIGHTS:
            x['v2_q_' + n] = '%.3f' % cq.q_of({c: r['s_' + c] for c in cq.CRITERIA}, n) if r['q'] is not None else ''
        x['v2_level'] = wst.update(r)[0]
    extra += V2
# COMM QUALITY per row (comm_score.py): S terms + Q for every weight set, S_gap from the row's
# map_gap_s (above); a row with no map latency in its window keeps the last known one.
last_ml = math.nan
for x in rows:
    t = float(x['timestamp'])
    ml = cs.f(x.get('map_latency_avg_ms'))
    last_ml = ml if not math.isnan(ml) else last_ml
    gap = cs.f(x.get('map_gap_s'))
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
    if not maps:   # no arrival log: map arrivals to 1 s from map_active
        maps = [float(x['timestamp']) for x in rows if x.get('map_active') == '1']
    sc = cs.run_scores(rows, maps, t0, min(t1, float(rows[-1]['timestamp'])))
    txt = cs.report(sc)
    if v2rows:     # QUALITY v2 of the whole recording: mean S over the seconds with the sender running
        ok = [r for r in v2rows if r['source'] in ('ok', 'LINK')]
        S2 = cq.run_terms(v2rows, cq.replay.arrivals)
        if S2:
            sc['v2'] = dict(S=S2, Q={n: cq.q_of(S2, n) for n in cq.WEIGHTS}, seconds=len(ok),
                            levels={lv: sum(1 for x in rows if x['v2_level'] == lv) for lv in
                                    ('OK', 'WATCH', 'WARNING', 'DEPLOY', 'ROVER', 'OFF')})
            txt += ('\nQUALITY v2 (map gap, map latency, on-time TF PDR, TF latency p95; %d s with the sender running):' % len(ok) +
                    '\n  S ' + '  '.join('%s %.2f' % (c, S2[c]) for c in cq.CRITERIA) +
                    '\n  Q ' + '  '.join('%s %.3f' % (n.upper() if n == cq.FINAL else n, v) for n, v in sc['v2']['Q'].items()) +
                    '\n  seconds per level: ' + '  '.join('%s %d' % kv for kv in sc['v2']['levels'].items()))
    if 'tf_pdr_ontime_percent' in extra:     # the same score with the on-time TF PDR (not the main score yet)
        sc_ot = cs.run_scores([dict(x, tf_pdr_percent=x['tf_pdr_ontime_percent']) for x in rows], maps, t0,
                              min(t1, float(rows[-1]['timestamp'])))
        mp = [float(x['map_pdr_ontime_percent']) for x in rows if x['map_pdr_ontime_percent'] != '']
        sc['ontime'] = dict(tf_pdr_mean=sc_ot['tf_pdr_mean'], S_tf_pdr=sc_ot['S']['tf_pdr'], Q=sc_ot['Q'],
                            map_pdr_mean=statistics.mean(mp) if mp else math.nan)
        txt += ('\n  ON-TIME PDR (late = lost): TF mean %.1f %% -> S %.2f | map mean %.1f %% | Q FINAL with it %.3f'
                % (sc_ot['tf_pdr_mean'], sc_ot['S']['tf_pdr'], sc['ontime']['map_pdr_mean'], sc_ot['Q']['final']))
    print(txt)
    with open(os.path.splitext(out)[0] + '_score.txt', 'w') as fh:
        fh.write(txt + '\n' + json.dumps(sc, indent=1) + '\n')
    summ = os.path.join(os.path.dirname(os.path.abspath(out)), 'comm_scores.csv')
    head = ['recording', 'start', 'duration_s', 'rows', 'tf_lat_med_ms', 'tf_pdr_mean', 'map_lat_med_ms',
            'maps', 'k_max'] + ['s_' + c for c in cs.CRITERIA] + ['q_' + n for n in cs.WEIGHTS] + \
           ['v2_q_' + n for n in cq.WEIGHTS] + ['v2_warning_s', 'v2_deploy_s']
    old = []
    if os.path.exists(summ):          # a re-merge replaces the recording's row
        with open(summ) as fh:
            old = [x for x in list(csv.reader(fh))[1:] if x and x[0] != os.path.basename(out)]
    with open(summ, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerows(old)
        w.writerow([os.path.basename(out), rows[0].get('datetime', ''), '%.0f' % (t1 - t0), len(rows)]
                   + ['%.1f' % sc[k] for k in ('tf_lat_med_ms', 'tf_pdr_mean', 'map_lat_med_ms')]
                   + [sc['maps'], sc['k_max']] + ['%.3f' % sc['S'][c] for c in cs.CRITERIA]
                   + ['%.3f' % sc['Q'][n] for n in cs.WEIGHTS]
                   + (['%.3f' % sc['v2']['Q'][n] for n in cq.WEIGHTS]
                      + [sc['v2']['levels']['WARNING'], sc['v2']['levels']['DEPLOY']] if 'v2' in sc else []))
    print('score -> %s_score.txt, %s' % (os.path.splitext(out)[0], summ))
