#!/usr/bin/env python3
"""MERGE for the Pi Zero 2W scenario (2026-12-25): the normal merge (merge_distance.py, run unchanged) and then
the two Pi Zero scores of comm_quality_zero.py added to the merged CSV and its _score.txt.
Usage:
  merge_zero.py METRICS.csv DISTANCE.csv T_START T_STOP OUT.csv BLACKBOX.log     (as merge_distance.py; used by
                                                                                  mesh_collect_zero.sh stop)
  merge_zero.py --add MERGED.csv BLACKBOX.log [--out NEW.csv]                    (add the scores to a recording
                                                                                  that is already merged)
  --tq TQ   (both forms) the laptop's batctl o TQ for Q-NEW4 and DROP: a tq_logger_zero.py log (logs/tq_STAMP.csv),
            or a mesh_capture.sh folder (data/relay/NAME: laptop + Pi Zero counters). Without it Q-NEW4 has no TQ
            (the 3 TF terms only) and NODE stays DIRECT.
Added CSV columns (comm_quality_zero.CSV_COLS):
  zb_map_dr (map delivery ratio %, last 15 s), zb_map_sent_dr / zb_map_got_dr (maps sent / arrived in it),
  zb_map_miss_run (maps missed in a row), zb_tf_gap_ms (longest TF silence in 6 s),
  z4_s_* / z4_q_* / z4_level   Q-ZERO4: the v2 metrics with the Pi Zero weights, and its level
  b4_s_* / b4_q_* / b4_level   Q-BEST4: map delivery, map age, on-time TF PDR, TF silence, and its level
  n4_tq_rover / n4_tq_zero     laptop batctl o TQ to the rover / to the Pi Zero
  n4_rover_via / n4_nodes      next hop to the rover (direct / node MAC), relay nodes in the table (MAC=TQ|..)
  n4_s_* / n4_q_* / n4_level   Q-NEW4 (2026-12-26): on-time TF PDR, TF silence, TF latency p95, TQ, and its level
  node_state                   DIRECT / COME-BACK / JOINING / READY / RELAY (the relay cycle, 2026-12-27)
_score.txt gets a 'PI ZERO SCORES' block (replaced, not repeated, when run again)."""
import csv, json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comm_quality as cq
import comm_quality_zero as cz

MARK = '=== PI ZERO SCORES (comm_quality_zero.py) ==='


def add(merged, bb, out=None, tq=None):
    out = out or merged
    with open(merged) as f:
        rd = csv.DictReader(f)
        cols = [c for c in rd.fieldnames if c not in cz.CSV_COLS and c not in cz.CSV_COLS_N4]
        rows = list(rd)
    if not rows:
        print('merge_zero: no rows in %s' % merged)
        return
    times = [float(x['timestamp']) for x in rows]
    tqs = cz.read_tq(tq) if tq else None
    zr = cz.replay(bb, times, tqs)
    sz, sb, sn, sd = cz.zero4_state(), cz.best4_state(), cz.N4State(), cz.NodeState()
    lz, lb, ln, ld = [], [], [], []
    for x, r in zip(rows, zr):
        a, b = sz.update(r)[0], sb.update(r)[0]
        c = sn.update(r)[0]
        d = sd.update(r, c)[0]
        lz.append(a)
        lb.append(b)
        ln.append(c)
        ld.append(d)
        r['hms'] = x.get('datetime', '')[11:19]
        x.update(cz.csv_values(r, a, b))
        x.update(cz.csv_values_n4(r, c, d))
    with open(out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols + cz.CSV_COLS + cz.CSV_COLS_N4, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
    arr = [t for t in cz.replay.arrivals if times[0] - 120 <= t <= times[-1] + 5]
    txt, js = cz.run_summary(zr, lz, lb, arr)
    try:
        dist = [float(x['slam_dist_m']) if x.get('slam_dist_m') else None for x in rows]
    except ValueError:
        dist = None
    t4, j4 = cz.run_summary_n4(zr, ln, ld, dist)
    txt = t4 + ('' if tq else '  (no TQ source given: Q-NEW4 without TQ, NODE not available)\n') + txt
    js.update(j4)
    old = [x.get('v2_level', '') for x in rows]
    if all(old):                               # the unchanged v2 level, for comparison
        txt += ('QUALITY v2 level (unchanged rules) for comparison: level changes %d | DEPLOY episodes %d, '
                'lengths %s s\n' % (sum(a != b for a, b in zip(old, old[1:])), len(cz.episodes(old)),
                                    cz.episodes(old)))
    print(txt, end='')
    score = os.path.splitext(out)[0] + '_score.txt'
    prev = ''
    if os.path.exists(score):
        with open(score) as fh:
            prev = fh.read().split(MARK)[0].rstrip('\n') + '\n'
    with open(score, 'w') as fh:
        fh.write(prev + MARK + '\n' + txt + json.dumps(js, indent=1) + '\n')
    print('MERGE ZERO: %d rows, Q-NEW4 + NODE + Q-ZERO4 + Q-BEST4 columns -> %s, scores -> %s' % (len(rows), out, score))


if __name__ == '__main__':
    a = sys.argv[1:]
    TQ = None
    if '--tq' in a:
        i = a.index('--tq')
        TQ = a[i + 1] if i + 1 < len(a) else None
        if TQ and not os.path.exists(TQ):
            print('merge_zero: TQ source %s not found: Q-NEW4 without TQ, no NODE' % TQ)
            TQ = None
        a = a[:i] + a[i + 2:]
    if a and a[0] == '--add':
        if len(a) < 3:
            sys.exit(__doc__)
        add(a[1], a[2], a[a.index('--out') + 1] if '--out' in a else None, TQ)
    elif len(a) == 6:
        rc = subprocess.call([sys.executable, os.path.join(HERE, 'merge_distance.py')] + a)
        if rc != 0 or not os.path.exists(a[4]):
            sys.exit('merge_distance.py failed (exit %d): no Pi Zero scores added' % rc)
        add(a[4], a[5], None, TQ)
    else:
        sys.exit(__doc__)
