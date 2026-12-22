#!/usr/bin/env python3
"""PDR and metrics BEFORE vs AFTER the role swap (2026-12-22). Same receiver code both ways
(tf_rolling_metrics_node; before: laptop sends, Pi receives; after: Pi sends, laptop receives).
Per recording: the receiver's TF PDR (blank = 0), on-time PDR (ontime_pdr.py), TF delivered by sequence
number (per sender session), per-message TF / map latency, longest map gap, and the 'blind' rows: no map for
> 6 s while the receiver's map PDR shows 100 % or blank.
Inputs: data/mesh_results_laptop_to_pi_preswap/ (copied from the Pi's ~/ros2_ws/mesh_results/, 25 Oct runs:
the only pre-swap rows whose per-message log still exists) and data/mesh_results_pi_to_laptop/.
Usage: compare_roles.py"""
import csv, re, statistics as st, sys, bisect, math
sys.path.insert(0, '/home/shadows/ros2_ws/tools/rover_pi'); import ontime_pdr as op
RX = re.compile(r'\[MESH_RX\] (tf|map) seq=(\d+) sent_time=([\d.]+) recv_time=([\d.]+)')
ST = re.compile(r'\[STATUS_RX\] stream=(tf|map) .*last_sequence_sent=(\d+)')
def logdata(path, t0, t1):
    msgs = {'tf': [], 'map': []}; last = {'tf': [], 'map': []}
    for line in open(path, errors='replace'):
        m = RX.search(line)
        if m and t0 <= float(m.group(4)) <= t1: msgs[m.group(1)].append((int(m.group(2)), float(m.group(3)), float(m.group(4))))
    return msgs
def f(v):
    try: x = float(v); return x if math.isfinite(x) else None
    except: return None
def analyze(name, rows, log):
    ts = [float(r['timestamp']) for r in rows]; t0, t1 = min(ts), max(ts)
    op.add_columns(rows, log)
    msgs = logdata(log, t0 - 6, t1)
    lat = sorted((r - s) * 1000 for _, s, r in msgs['tf']); mlat = sorted((r - s) * 1000 for _, s, r in msgs['map'])
    # true delivery by sequence numbers (within one session: largest run of increasing seqs)
    segs, cur = [], []                     # per sender session (sequence numbers restart with the relay)
    for x in sorted(msgs['tf'], key=lambda x: x[1]):
        if cur and x[0] < cur[-1][0]: segs.append(cur); cur = []
        cur.append(x)
    segs += [cur] if cur else []
    sent = sum(max(s for s, _, _ in g) - min(s for s, _, _ in g) + 1 for g in segs)
    true = 100.0 * sum(len({s for s, _, _ in g}) for g in segs) / sent if sent else None
    arr = sorted(r for _, _, r in msgs['map']); gaps = [b - a for a, b in zip(arr, arr[1:])]
    rec = [f(r['tf_pdr_percent']) for r in rows]; ot = [f(r['tf_pdr_ontime_percent']) for r in rows]
    mot = [f(r['map_pdr_ontime_percent']) for r in rows]
    # blind rows: no map for > 6 s at this row, but the receiver's map PDR is 100 or blank
    blind = tot = 0
    for r, T in zip(rows, ts):
        i = bisect.bisect_right(arr, T)
        if i and T - arr[i - 1] > 6:
            tot += 1; mp = f(r['map_pdr_percent']); blind += (mp is None or mp >= 100)
    mean0 = lambda v: st.mean([x if x is not None else 0 for x in v])
    p = lambda v, q: v[int(q * (len(v) - 1))] if v else float('nan')
    print('%-34s rows %4d | recv TF PDR mean %5.1f (blank %3d, <100 %3d) | ON-TIME TF %5.1f map %5.1f | by seq %5.1f | TF lat med %5.0f p95 %6.0f ms | map lat med %5.0f | map gap max %5.1f s | no-map>6s rows %3d, of them PDR 100/blank %3d'
          % (name, len(rows), mean0(rec), rec.count(None), sum(1 for x in rec if x is not None and x < 100), mean0(ot),
             st.mean([x for x in mot if x is not None]) if any(x is not None for x in mot) else float('nan'),
             true or float('nan'), p(lat, .5), p(lat, .95), p(mlat, .5), max(gaps) if gaps else float('nan'), tot, blind))
P = '/home/shadows/ros2_ws/data/mesh_results_laptop_to_pi_preswap/'
pre = [r for r in csv.DictReader(open(P + 'mesh_runs_hops.csv')) if r['datetime'].startswith('2026-10-25')]
print('== BEFORE the swap (laptop sends, Pi receives; same receiver code)')
for sc in sorted({r['scenario_id'] for r in pre}, key=int):
    analyze('25 Oct scenario %s' % sc, [r for r in pre if r['scenario_id'] == sc], P + 'tf_blackbox_hops.log')
print('== AFTER the swap (Pi sends, laptop receives)')
Q = '/home/shadows/ros2_ws/data/mesh_results_pi_to_laptop/'
for fn, nm in (('merged_20261222_032120.csv', '22 Dec 03:21 range run 1'), ('merged_20261222_105319.csv', '22 Dec 10:53 drive'),
               ('merged_20261222_115937.csv', '22 Dec 11:59 autonomous 5 min')):
    analyze(nm, list(csv.DictReader(open(Q + fn))), Q + 'tf_blackbox_hops.log')
