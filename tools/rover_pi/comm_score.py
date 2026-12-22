#!/usr/bin/env python3
"""Communication quality score Q = sum(w * S) of a mesh recording (used by mesh_live.py and merge_distance.py).

Criteria (scales as in the field-test report, reports/journal_paper/scripts/comm_analysis.py):
  S_tflat  median TF latency:  1 at <= 100 ms, 0 at >= 1000 ms, straight line between
  S_tfpdr  mean TF PDR:        1 at >= 99 %,  0 at <= 85 %   (an empty window counts as 0 %)
  S_maplat median map latency: 1 at <= 300 ms, 0 at >= 3000 ms
  S_gap    map gaps: k = maps missed in a row = round(gap / 3 s) - 1; k 0/1/2/3+ -> 1.0/0.7/0.3/0
           (one row: the current gap; a whole recording: time-weighted over all gaps, the gaps cut
           by the start and the end included)
Weights (user's table 2026-12-19, order TF latency, TF PDR, map latency, map gap); FINAL is the main score.
Usage alone: comm_score.py MERGED.csv   -> prints the recording's scores."""
import csv, math, statistics, sys

CRITERIA = ('tf_lat', 'tf_pdr', 'map_lat', 'map_gap')
WEIGHTS = {                       # tf_lat, tf_pdr, map_lat, map_gap
    'final':      (0.25, 0.15, 0.20, 0.40),
    'subjective': (0.30, 0.10, 0.25, 0.35),
    'ahp':        (0.170, 0.073, 0.284, 0.473),
    'merec':      (0.487, 0.088, 0.279, 0.145),
    'critic':     (0.217, 0.187, 0.388, 0.209),
    'entropy':    (0.239, 0.075, 0.518, 0.169),
}
MAP_PERIOD = 3.0
K_VALUE = {0: 1.0, 1: 0.7, 2: 0.3}          # 3 or more missed maps in a row -> 0


def f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else math.nan
    except (TypeError, ValueError):
        return math.nan


def lin(x, good, bad):
    """1 at `good`, 0 at `bad`, straight line between, clipped; no value = 0."""
    if math.isnan(x):
        return 0.0
    return min(max((x - bad) / (good - bad), 0.0), 1.0)


def k_of(gap):
    return max(int(round(gap / MAP_PERIOD)) - 1, 0)


def s_gap_of(gap):
    return 1.0 if math.isnan(gap) else K_VALUE.get(k_of(gap), 0.0)


def terms(tf_lat, tf_pdr, map_lat, s_gap):
    return (lin(tf_lat, 100, 1000), lin(0.0 if math.isnan(tf_pdr) else tf_pdr, 99, 85),
            lin(map_lat, 300, 3000), s_gap)


def q(s, name='final'):
    w = WEIGHTS[name]                        # normalized: CRITIC / Entropy were rounded to a sum of 1.001
    return sum(a * v for a, v in zip(w, s)) / sum(w)


def row_terms(tf_lat, tf_pdr, map_lat, gap):
    """One row: the receiver's rolling-window values + the current map gap (s, nan = none yet)."""
    return terms(f(tf_lat), f(tf_pdr), f(map_lat), s_gap_of(f(gap)))


def run_scores(rows, map_times, t0, t1):
    """A whole recording, as the report scores a run: median TF latency, mean TF PDR (empty = 0),
    median map latency, time-weighted gap value. rows: dicts with the receiver's columns."""
    med = lambda c: statistics.median(v) if (v := [x for x in (f(r.get(c)) for r in rows) if not math.isnan(x)]) else math.nan
    pdr = [f(r.get('tf_pdr_percent')) for r in rows]
    pdr_mean = statistics.mean([0.0 if math.isnan(x) else x for x in pdr]) if pdr else math.nan
    m = sorted(t for t in map_times if t0 <= t <= t1)
    gaps = [b - a for a, b in zip(m, m[1:])] + ([m[0] - t0 + 1.0, t1 - m[-1] + 1.0] if m else [t1 - t0 + 1.0])
    share = [0.0] * 4
    for g in gaps:
        share[min(k_of(g), 3)] += g
    tot = sum(share)
    sg = sum(share[k] / tot * K_VALUE[k] for k in range(3)) if tot else 0.0
    s = terms(med('tf_latency_avg_ms'), pdr_mean, med('map_latency_avg_ms'), sg)
    return dict(tf_lat_med_ms=med('tf_latency_avg_ms'), tf_pdr_mean=pdr_mean,
                map_lat_med_ms=med('map_latency_avg_ms'), maps=len(m), k_max=max(k_of(g) for g in gaps),
                gap_share_k0_k1_k2_k3=[round(x / tot, 3) if tot else 0 for x in share],
                S=dict(zip(CRITERIA, s)), Q={n: q(s, n) for n in WEIGHTS})


def report(sc):
    lines = ['COMM QUALITY (Q = sum w*S, 1 = best):',
             '  TF latency median %.0f ms -> S %.2f | TF PDR mean %.1f %% -> S %.2f' % (
                 sc['tf_lat_med_ms'], sc['S']['tf_lat'], sc['tf_pdr_mean'], sc['S']['tf_pdr']),
             '  map latency median %.0f ms -> S %.2f | map gaps (k0/k1/k2/k3+ time share %s, k max %d, %d maps) -> S %.2f' % (
                 sc['map_lat_med_ms'], sc['S']['map_lat'], sc['gap_share_k0_k1_k2_k3'], sc['k_max'], sc['maps'],
                 sc['S']['map_gap']),
             '  Q  ' + '  '.join('%s %.3f' % (n.upper() if n == 'final' else n, v) for n, v in sc['Q'].items())]
    return '\n'.join(lines)


if __name__ == '__main__':
    with open(sys.argv[1]) as fh:
        rows = list(csv.DictReader(fh))
    t = [f(r['timestamp']) for r in rows]
    maps = [f(r['timestamp']) for r in rows if r.get('map_active') == '1']   # no raw log: 1 s resolution
    print(report(run_scores(rows, maps, min(t), max(t))))
