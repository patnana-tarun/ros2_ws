#!/usr/bin/env python3
"""CALIBRATION of communication quality v2 (2026-12-22), from every recording that has a per-message log.
  1. Candidate metrics, per second: TF PDR (receiver's) vs on-time TF PDR; TF latency (receiver's window
     average) vs TF latency p95. Judged on (a) blindness: seconds with no map for > 6 s in which the metric
     still scores perfect, (b) AUC for "the map backstop (map age > 7 s) fires within the next 10 s".
  2. Weights for the 4 criteria (map gap, map latency, chosen TF PDR, chosen TF latency): subjective
     (project requirements), AHP, CRITIC, Entropy, MEREC (same formulas as
     mesh_results_data/weights/weights_calculator_kit/weights_calculator.py, in numpy), on 60 s segments;
     Kendall tau between the rankings, +/-20 % sensitivity.
  3. Early-warning thresholds: every warning rule replayed second by second with persistence; lead time
     before each backstop event and false alarms (warnings with no backstop within 30 s).
Usage: comm_calibrate.py [OUT.md]       (default data/comm_calibration/report.md)"""
import csv, glob, math, os, statistics, sys
import numpy as np
from scipy.stats import kendalltau
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_quality as cq

D = os.path.expanduser('~/ros2_ws/data')
POST = D + '/mesh_results_pi_to_laptop'
PRE = D + '/mesh_results_laptop_to_pi_preswap'
OUT = sys.argv[1] if len(sys.argv) > 1 else D + '/comm_calibration/report.md'
os.makedirs(os.path.dirname(OUT), exist_ok=True)
L = []


def say(s=''):
    print(s)
    L.append(s)


def f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ 1. data: per-second rows, both versions
recs = []                      # (name, direction, rows) ; each row: comm_quality row + receiver's old values
for fn in sorted(glob.glob(POST + '/merged_2026121[89]_*.csv') + glob.glob(POST + '/merged_202612[2-3]*.csv')):
    R = list(csv.DictReader(open(fn)))
    if len(R) < 60:
        continue
    rows = cq.replay(POST + '/tf_blackbox_hops.log', 0, 0, times=[float(r['timestamp']) for r in R])
    rows[0]['arrivals'] = cq.replay.arrivals
    for r, m in zip(rows, R):
        r['old_pdr'], r['old_lat'] = f(m['tf_pdr_percent']), f(m['tf_latency_avg_ms'])
    recs.append((os.path.basename(fn)[7:22], 'Pi->laptop', rows))
pre = [r for r in csv.DictReader(open(PRE + '/mesh_runs_hops.csv')) if r['datetime'].startswith('2026-10-25')]
for key in sorted({(r['scenario_id'], r['run_id']) for r in pre}, key=lambda k: (int(k[0]), int(k[1]))):
    R = [r for r in pre if (r['scenario_id'], r['run_id']) == key]
    if len(R) < 30:
        continue
    rows = cq.replay(PRE + '/tf_blackbox_hops.log', 0, 0, times=[float(r['timestamp']) for r in R])
    rows[0]['arrivals'] = cq.replay.arrivals
    for r, m in zip(rows, R):
        r['old_pdr'], r['old_lat'] = f(m['tf_pdr_percent']), f(m['tf_latency_avg_ms'])
    recs.append(('25Oct sc%s/%s' % key, 'laptop->Pi', rows))
ALL = [r for _, _, rows in recs for r in rows]
VALID = [r for r in ALL if r['source'] in ('ok', 'LINK')]
say('# Communication quality v2: calibration (%d recordings / runs, %d seconds, %d with the sender running)'
    % (len(recs), len(ALL), len(VALID)))
say()
say('Post-swap (Pi sends): %d recordings 18-22 Dec; pre-swap (laptop sends): %d runs of 25 Oct.'
    % (sum(d == 'Pi->laptop' for _, d, _ in recs), sum(d == 'laptop->Pi' for _, d, _ in recs)))

# backstop events: first second of each period with map age > 7 s (sender running)
for _, _, rows in recs:
    for r in rows:
        r['breach'] = (r['source'] in ('ok', 'LINK') and r['map_age_s'] is not None
                       and r['map_age_s'] > cq.THRESH['deploy_map_age_s'])
    for i, r in enumerate(rows):
        r['breach_soon'] = any(x['breach'] for x in rows[i + 1:i + 11]) if not r['breach'] else None
# ------------------------------------------------------------------ candidates
CAND = {
    'TF PDR (receiver)': (lambda r: r['old_pdr'] if r['old_pdr'] is not None else 0.0, 'low', cq.ANCHORS['tf_pdr']),
    'TF PDR on-time': (lambda r: r['tf_pdr_ot'] if r['tf_pdr_ot'] is not None else 0.0, 'low', cq.ANCHORS['tf_pdr']),
    'TF latency (receiver avg)': (lambda r: r['old_lat'] if r['old_lat'] is not None else 1e9, 'high', cq.ANCHORS['tf_lat']),
    'TF latency p95': (lambda r: r['tf_lat_p95_ms'] if r['tf_lat_p95_ms'] is not None else 1e9, 'high', cq.ANCHORS['tf_lat']),
}


def auc(pos, neg):
    """P(a random positive looks worse than a random negative); ties count half."""
    if not pos or not neg:
        return float('nan')
    allv = sorted([(v, 1) for v in pos] + [(v, 0) for v in neg])
    rank, i, rs = {}, 0, 0.0
    while i < len(allv):
        j = i
        while j < len(allv) and allv[j][0] == allv[i][0]:
            j += 1
        for k in range(i, j):
            if allv[k][1]:
                rs += (i + j + 1) / 2.0
        i = j
    n1, n0 = len(pos), len(neg)
    return (rs - n1 * (n1 + 1) / 2.0) / (n1 * n0)


say()
say('## 1. Which TF PDR and which TF latency')
say()
nomap = [r for r in VALID if r['map_age_s'] is not None and r['map_age_s'] > 6]
pred = [r for r in VALID if r['breach_soon'] is not None]
say('Seconds with no map for > 6 s: %d. Prediction set (backstop not yet firing): %d seconds, %d of them '
    'followed by the backstop within 10 s.' % (len(nomap), len(pred), sum(r['breach_soon'] for r in pred)))
say()
say('| Metric | perfect score while no map > 6 s | AUC: backstop within 10 s |')
say('|---|---|---|')
choice = {}
for name, (get, bad, (good, worst)) in CAND.items():
    blind = sum(1 for r in nomap if cq.lin(get(r), good, worst) >= 1.0)
    sgn = -1 if bad == 'low' else 1
    a = auc([sgn * get(r) for r in pred if r['breach_soon']], [sgn * get(r) for r in pred if not r['breach_soon']])
    choice[name] = (blind / len(nomap) if nomap else float('nan'), a)
    say('| %s | %.0f %% (%d of %d) | %.3f |' % (name, 100.0 * blind / max(len(nomap), 1), blind, len(nomap), a))
say()

# ------------------------------------------------------------------ 2. weights on 60 s segments
CR = list(cq.CRITERIA)
seg = []
for name, _, rows in recs:
    for i in range(0, len(rows) - 59, 60):
        s = [r for r in rows[i:i + 60] if r['source'] in ('ok', 'LINK')]
        if len(s) >= 30:
            S = cq.run_terms(rows[i:i + 60], rows[0]['arrivals'])
            seg.append([S[c] for c in CR])
X = np.array(seg)
say('## 2. Weights (60 s segments, %d of them: S_gap by the project gap rule, the others the mean per-second S)' % len(X))
say()


def critic(X):
    sd = X.std(axis=0)
    r = np.nan_to_num(np.corrcoef(X, rowvar=False))
    c = sd * (1 - r).sum(axis=0)
    return c / c.sum()


def entropy(X):
    P = (X + 1e-9) / (X + 1e-9).sum(axis=0)
    e = -(P * np.log(P)).sum(axis=0) / np.log(len(X))
    d = 1 - e
    return d / d.sum()


def merec(X):
    Y = np.clip(X, 1e-3, None)
    N = Y.min(axis=0) / Y
    S = np.log(1 + np.abs(np.log(N)).mean(axis=1))
    E = np.array([np.abs(np.log(1 + np.abs(np.log(np.delete(N, j, axis=1))).mean(axis=1)) - S).sum()
                  for j in range(N.shape[1])])
    return E / E.sum()


# AHP: pairwise judgements from the project requirements (order map_gap, map_lat, tf_pdr, tf_lat)
AHP = np.array([[1, 2, 4, 3],
                [1 / 2, 1, 3, 2],
                [1 / 4, 1 / 3, 1, 1 / 2],
                [1 / 3, 1 / 2, 2, 1]], float)
vals, vecs = np.linalg.eig(AHP)
k = int(np.argmax(vals.real))
w_ahp = np.abs(vecs[:, k].real)
w_ahp /= w_ahp.sum()
cr = ((vals[k].real - 4) / 3) / 0.90
W = {'subjective': np.array([cq.WEIGHTS['subjective'][c] for c in CR]), 'AHP': w_ahp,
     'CRITIC': critic(X), 'Entropy': entropy(X), 'MEREC': merec(X)}
say('| Method | ' + ' | '.join(CR) + ' |')
say('|---|' + '---|' * len(CR))
for n, w in W.items():
    say('| %s | %s |' % (n, ' | '.join('%.3f' % x for x in w)))
say()
say('AHP consistency ratio CR = %.3f (%s).' % (cr, 'OK, < 0.10' if cr < 0.10 else 'too high'))
base = X @ W['subjective']
say()
say('Kendall tau of the segment ranking vs subjective: ' + ', '.join(
    '%s %.2f' % (n, kendalltau(base, X @ w)[0]) for n, w in W.items() if n != 'subjective'))
rng = np.random.default_rng(0)
taus = []
for _ in range(2000):
    w2 = W['subjective'] * rng.uniform(0.8, 1.2, 4)
    taus.append(kendalltau(base, X @ (w2 / w2.sum()))[0])
say('Sensitivity, subjective weights each +/-20 %% at random (2000 trials): worst Kendall tau %.3f.' % min(taus))
say()
for n, w in W.items():
    cq.WEIGHTS[n] = dict(zip(CR, w))

# ------------------------------------------------------------------ 3. thresholds
say('## 3. Early-warning rules, replayed second by second (persistence %d s, clear after %d s)'
    % (cq.PERSIST_S, cq.CLEAR_S))
say()


def evaluate(rule, persist=None):
    """rule(r) -> bool per second; raised after `persist` bad seconds in a row, ends after CLEAR_S good ones.
    An event (backstop firing) is warned if a warning episode was already on 2 s before it; lead = event -
    episode start. A false alarm = an episode with no event from its start to 30 s after its end."""
    persist = persist or cq.PERSIST_S
    caught, leads, false, events, warned_s, total_s = 0, [], 0, 0, 0, 0
    for _, _, rows in recs:
        eps, cnt, good, start = [], 0, 0, None
        for i, r in enumerate(rows):
            ok = r['source'] in ('ok', 'LINK')
            bad = ok and rule(r)
            cnt = cnt + 1 if bad else 0
            good = 0 if bad else good + 1
            if start is None and cnt >= persist:
                start = i
            elif start is not None and good >= cq.CLEAR_S:
                eps.append((start, i))
                start = None
            warned_s += start is not None
            total_s += ok
        if start is not None:
            eps.append((start, len(rows) - 1))
        ev = [i for i, r in enumerate(rows) if r['breach'] and (i == 0 or not rows[i - 1]['breach'])]
        events += len(ev)
        for e in ev:
            ep = [x for x in eps if x[0] <= e - 2 <= x[1]]
            if ep:
                caught += 1
                leads.append(e - ep[0][0])
        false += sum(1 for st, en in eps if not any(st <= e <= en + 30 for e in ev))
        global NUIS
        NUIS += sum(1 for st, en in eps if all(
            (x['map_gap_s'] or 0) <= 6 and (x['tf_lat_p95_ms'] or 0) <= 300 and (x['tf_pdr_ot'] or 100) >= 95
            and (x['map_lat_ms'] or 0) <= 500 for x in rows[max(st - 5, 0):en + 1]))
    return events, caught, leads, false, warned_s, total_s


NUIS = 0


hours = sum(1 for r in VALID) / 3600.0
say('%d backstop events (map age > 7 s) in %.2f h with the sender running.' % (
    sum(1 for _, _, rows in recs for i, r in enumerate(rows) if r['breach'] and (i == 0 or not rows[i - 1]['breach'])), hours))
say()
say('| Rule | events warned >= 2 s ahead | median lead s | false alarms | false / hour | time in warning |')
say('|---|---|---|---|---|---|')
rules = {}
for qw in (0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.6):
    rules['Q < %.2f' % qw] = (lambda qw: lambda r: r['q'] is not None and r['q'] < qw)(qw)
for v in (300, 500, 1000):
    rules['TF lat p95 > %d ms' % v] = (lambda v: lambda r: r['tf_lat_p95_ms'] is not None and r['tf_lat_p95_ms'] > v)(v)
for v in (95, 90, 80):
    rules['TF PDR on-time < %d %%' % v] = (lambda v: lambda r: r['tf_pdr_ot'] is not None and r['tf_pdr_ot'] < v)(v)
for v in (500, 1000, 2000):
    rules['map lat > %d ms' % v] = (lambda v: lambda r: r['map_lat_ms'] is not None and r['map_lat_ms'] > v)(v)
for v in (4.0, 4.5, 5.5):
    rules['map age > %.1f s' % v] = (lambda v: lambda r: r['map_age_s'] is not None and r['map_age_s'] > v)(v)
for v in (200, 180, 150):
    rules['TQ < %d' % v] = (lambda v: lambda r: r['tq_known'] and (r['tq'] is None or r['tq'] < v))(v)
Qw = lambda r, v: r['q'] is not None and r['q'] < v
hard = lambda r: ((r['tf_lat_p95_ms'] or 0) > 500 or (r['tf_pdr_ot'] is not None and r['tf_pdr_ot'] < 80)
                  or (r['map_lat_ms'] or 0) > 1000 or (r['map_age_s'] or 0) > 4.5)
rules['COMBINED: Q < 0.80 or any hard limit'] = lambda r: Qw(r, 0.80) or hard(r)
rules['COMBINED: Q < 0.70 or any hard limit'] = lambda r: Qw(r, 0.70) or hard(r)
rules['WARNING: Q < 0.60 or 2+ hard limits'] = lambda r: Qw(r, 0.60) or sum([
    (r['tf_lat_p95_ms'] or 0) > 500, r['tf_pdr_ot'] is not None and r['tf_pdr_ot'] < 80,
    (r['map_lat_ms'] or 0) > 1000, (r['map_age_s'] or 0) > 4.5]) >= 2
res = {}
for name, rule in rules.items():
    ev, caught, leads, false, ws, ts = evaluate(rule)
    res[name] = (ev, caught, leads, false)
    say('| %s | %d / %d | %s | %d | %.1f | %.1f %% |' % (name, caught, ev, '%.0f' % statistics.median(leads) if leads else '-',
                                                         false, false / hours, 100.0 * ws / max(ts, 1)))
say()
say('### The live rules (comm_quality.WarningState, the code the monitor runs)')
say()
say('| Level reached | events warned >= 2 s ahead | median lead s | no backstop within 30 s | per hour | time at this level or above | raised on a healthy link |')
say('|---|---|---|---|---|---|---|')
for lv in (('WATCH', 'WARNING', 'DEPLOY'), ('WARNING', 'DEPLOY')):
    for _, _, rows in recs:
        ws = cq.WarningState()
        for r in rows:
            r['level'] = ws.update(r)[0]
    NUIS = 0
    ev, caught, leads, false, wsn, ts = evaluate(lambda r, lv=lv: r['level'] in lv and r['level'] != 'DEPLOY', 1)
    say('| %s | %d / %d | %s | %d | %.1f | %.1f %% | %d |' % (lv[0], caught, ev, '%.0f' % statistics.median(leads) if leads else '-',
                                                          false, false / hours, 100.0 * wsn / max(ts, 1), NUIS))
say()
say('Persistence (COMBINED: Q < 0.80 or any hard limit):')
say()
say('| persist s | warned | median lead s | false alarms | false / hour |')
say('|---|---|---|---|---|')
for p in (1, 2, 3, 5, 8):
    ev, caught, leads, false, ws, ts = evaluate(rules['COMBINED: Q < 0.80 or any hard limit'], p)
    say('| %d | %d / %d | %s | %d | %.1f |' % (p, caught, ev, '%.0f' % statistics.median(leads) if leads else '-', false, false / hours))
say()
with open(OUT, 'w') as fh:
    fh.write('\n'.join(L) + '\n')
print('report ->', OUT)
