#!/usr/bin/env python3
"""COMMUNICATION QUALITY v2 (2026-12-22, metrics only): per-second metrics, score Q and warning levels,
computed from the receiver's black-box log (tf_blackbox_hops.log: one line per received /mesh message,
written and flushed as it arrives). The SAME code is used live (mesh_live.py) and offline (merge_distance.py),
so the numbers always mean the same thing. It only computes and prints: it does not act on the rover.

Per second T (window = the last WINDOW_S = 6 s, as the receiver's rolling window):
  map_gap_s      the gap the second is in: time since the last map arrival (a map arrived in this second:
                 the completed gap). k = round(gap / 3 s) - 1 maps missed in a row (map freshness requirement).
  map_age_s      time since the last map ARRIVAL (the relay-deployment backstop: > 7 s, rule unchanged).
  map_lat_ms     median latency of the maps that arrived in the window (none: the last known value).
  tf_pdr_ot      ON-TIME TF PDR %: TF messages SENT in the window (send time; lost ones placed by their
                 sequence numbers between received ones and the sender's heartbeats) that ARRIVED by T.
                 Late = lost (user's rule). Blank only while the sender is known to be off.
  tf_lat_p95_ms  95th percentile of the latencies of the TF that arrived in the window; while no TF has
                 arrived for > 1 s the time since the last arrival is a lower bound and is used instead.
  tq             BATMAN link quality: the receiver's last report, or (mesh_live.py) the laptop's own batctl table.
  source         ok | LINK (nothing arrives) | ROVER (heartbeats arrive but no new TF: the rover's own TF
                 stopped, e.g. an EKF stall; not a link problem) | OFF (nothing arrives but the route is good:
                 the rover stack is not running). Q and warnings only count 'ok' and 'LINK' seconds.
Score: Q = sum w * S over the 4 criteria (S from 1 = good to 0 = bad, anchors in ANCHORS, weights in WEIGHTS).
Warnings (WarningState, levels OK / WATCH / WARNING / DEPLOY): a condition must hold for several seconds in a
row to raise a warning and be clear for CLEAR_S seconds to end it (no false alarms from one bad second);
DEPLOY = WARNING for DEPLOY_AFTER_S seconds in a row (printed only)."""
import bisect, collections, json, math, re, statistics

WINDOW_S = 6.0
MAP_PERIOD = 3.0
K_VALUE = {0: 1.0, 1: 0.7, 2: 0.3}                  # k >= 3 -> 0 (map freshness requirement)
CRITERIA = ('map_gap', 'map_lat', 'tf_pdr', 'tf_lat')

# anchors: value scoring 1 (good) and 0 (bad), the project scales (as comm_score.py)
ANCHORS = {'map_lat': (300.0, 3000.0), 'tf_pdr': (99.0, 85.0), 'tf_lat': (100.0, 1000.0)}
# weights: the user's table (2026-12-19, the same as comm_score.py); FINAL is the main score
WEIGHTS = {
    'final':      {'tf_lat': 0.25,  'tf_pdr': 0.15,  'map_lat': 0.20,  'map_gap': 0.40},
    'subjective': {'tf_lat': 0.30,  'tf_pdr': 0.10,  'map_lat': 0.25,  'map_gap': 0.35},
    'ahp':        {'tf_lat': 0.170, 'tf_pdr': 0.073, 'map_lat': 0.284, 'map_gap': 0.473},
    'merec':      {'tf_lat': 0.487, 'tf_pdr': 0.088, 'map_lat': 0.279, 'map_gap': 0.145},
    'critic':     {'tf_lat': 0.217, 'tf_pdr': 0.187, 'map_lat': 0.388, 'map_gap': 0.209},
    'entropy':    {'tf_lat': 0.239, 'tf_pdr': 0.075, 'map_lat': 0.518, 'map_gap': 0.169},
}
FINAL = 'final'
# warning thresholds (set 22 Dec with the earlier v2 weights; recheck with these weights); persistence in s
THRESH = {
    'q_watch': 0.90, 'tq_watch': 150,            # WATCH (early): either, for PERSIST_WATCH_S seconds
    'q_warn': 0.70,                              # WARNING: Q below this, or map age over map_age_s, or 2+ hard limits
    'tf_lat_p95_ms': 500.0, 'tf_pdr_ot': 80.0, 'map_lat_ms': 2000.0,   # hard limits (no TQ: user, 24 Dec)
    'map_age_s': 7.0,                            # no map for 7 s: a WARNING condition, active at once
}
PERSIST_WATCH_S = 5
PERSIST_S = 3
CLEAR_S = 5
DEPLOY_AFTER_S = 5                               # DEPLOY = WARNING for this many seconds in a row (user, 24 Dec)

RX = re.compile(r'\[MESH_RX\] (tf|map) seq=(\d+) sent_time=([\d.]+) recv_time=([\d.]+) latency_ms=([-\d.]+)')
HB = re.compile(r'^\[([\d\-T:.]+)\] \[STATUS_RX\] stream=(tf|map) session_id=(\d+) last_sequence_sent=(\d+)')
REP = re.compile(r'^\[([\d\-T:.]+)\] \[REPORT\] (\{.*\})')


def _iso(s):
    import datetime
    return datetime.datetime.fromisoformat(s).timestamp()


def lin(x, good, bad):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return 0.0
    return min(max((x - bad) / (good - bad), 0.0), 1.0)


def k_of(gap):
    return max(int(round(gap / MAP_PERIOD)) - 1, 0)


def s_terms(r):
    """S per criterion for one row (dict from Quality.row)."""
    g = r.get('map_gap_s')
    return {'map_gap': 1.0 if g is None else K_VALUE.get(k_of(g), 0.0),
            'map_lat': lin(r.get('map_lat_ms'), *ANCHORS['map_lat']),
            'tf_pdr': lin(r.get('tf_pdr_ot') if r.get('tf_pdr_ot') is not None else 0.0, *ANCHORS['tf_pdr']),
            'tf_lat': lin(r.get('tf_lat_p95_ms'), *ANCHORS['tf_lat'])}


def gap_score(arrivals, t0, t1):
    """Run-level S_gap, the project's definition (comm_score.run_scores): every gap between map arrivals in
    [t0, t1] (edges included) is scored by its k, weighted by its length."""
    m = sorted(t for t in arrivals if t0 <= t <= t1)
    gaps = [b - a for a, b in zip(m, m[1:])] + ([m[0] - t0 + 1.0, t1 - m[-1] + 1.0] if m else [t1 - t0 + 1.0])
    tot = sum(gaps)
    return sum(g * K_VALUE.get(k_of(g), 0.0) for g in gaps) / tot if tot else 1.0


def run_terms(rows, arrivals):
    """Run-level S per criterion: S_gap by gap_score, the others the mean of the per-second S over the
    seconds with the sender running (source ok / LINK)."""
    ok = [r for r in rows if r['source'] in ('ok', 'LINK')]
    if not ok:
        return None
    S = {c: statistics.mean(r['s_' + c] for r in ok) for c in CRITERIA}
    S['map_gap'] = gap_score(arrivals, rows[0]['t'], rows[-1]['t'])
    return S


def q_of(s, name=None):
    w = WEIGHTS[name or FINAL]
    return sum(w[c] * s[c] for c in CRITERIA) / sum(w[c] for c in CRITERIA)


class Quality:
    """Feed black-box log lines in order (feed), ask for the metrics of second T (row)."""

    def __init__(self):
        self.tf = collections.deque()        # (recv, seq, sent, lat_ms)
        self.maps = collections.deque()      # (recv, seq, sent, lat_ms)
        self.hb = collections.deque()        # (recv, seq) tf heartbeats
        self.map_arrivals = []               # all map arrival times (for the gap)
        self.tq = None
        self.tq_t = None
        self.tq_seen = False                 # the receiver reports TQ at all (explorer_mac set)
        self.tq_from_report = True           # False: TQ is set from outside (live monitor: local batctl)
        self.last_map_lat = None

    def feed(self, line):
        m = RX.search(line)
        if m:
            kind, seq, sent, recv, lat = m.group(1), int(m.group(2)), float(m.group(3)), float(m.group(4)), float(m.group(5))
            if kind == 'tf' and self.tf and seq < self.tf[-1][1] - 100:
                self.tf.clear()                       # relay restarted: sequence numbers start again
                self.hb.clear()
            (self.tf if kind == 'tf' else self.maps).append((recv, seq, sent, lat))
            if kind == 'map':
                self.map_arrivals.append(recv)
            return recv
        m = HB.search(line)
        if m and m.group(2) == 'tf':
            t = _iso(m.group(1))
            if self.hb and int(m.group(4)) < self.hb[-1][1] - 100:
                self.hb.clear()
            self.hb.append((t, int(m.group(4))))
            return t
        m = REP.search(line)
        if m:
            try:
                r = json.loads(m.group(2))
            except ValueError:
                return None
            if self.tq_from_report:
                self.tq, self.tq_t = r.get('tq'), _iso(m.group(1))
                self.tq_seen = self.tq_seen or self.tq is not None
            return self.tq_t
        return None

    def _trim(self, T):
        for d in (self.tf, self.maps, self.hb):
            while d and d[0][0] < T - 30:
                d.popleft()

    def row(self, T):
        self._trim(T)
        lo = T - WINDOW_S
        r = {'t': T}
        # --- map gap / age / latency
        i = bisect.bisect_right(self.map_arrivals, T)
        if i:
            last = self.map_arrivals[i - 1]
            r['map_age_s'] = T - last
            r['map_gap_s'] = (last - self.map_arrivals[i - 2]) if (T - last < 1.0 and i >= 2) else T - last
        else:
            r['map_age_s'] = r['map_gap_s'] = None
        ml = [lat for rc, _, _, lat in self.maps if lo < rc <= T]
        if ml:
            self.last_map_lat = statistics.median(ml)
        r['map_lat_ms'] = self.last_map_lat
        # --- TF latency p95 (arrivals in the window) + stall lower bound
        tl = sorted(lat for rc, _, _, lat in self.tf if lo < rc <= T)
        p95 = tl[int(0.95 * (len(tl) - 1))] if tl else None
        arrived = [rc for rc, _, _, _ in self.tf if rc <= T]
        last_rx = arrived[-1] if arrived else None
        if last_rx is not None and T - last_rx > 1.0:
            p95 = max(p95 or 0.0, (T - last_rx) * 1000.0)
        r['tf_lat_p95_ms'] = p95
        r['tf_lat_med_ms'] = statistics.median(tl) if tl else None
        # --- on-time TF PDR: anchors (seq, send time) from received messages and heartbeats known by T
        anchors = {}
        for rc, seq, sent, _ in self.tf:
            if rc <= T:
                anchors[seq] = sent
        hbs = [(rc, s) for rc, s in self.hb if rc <= T]
        for rc, s in hbs:
            anchors.setdefault(s, rc)            # heartbeat: seq s was sent by its arrival time
        r['source'] = 'ok'
        if anchors:
            keys = sorted(anchors)
            sent_n = ontime = 0
            got = {seq for rc, seq, _, _ in self.tf if rc <= T}
            for a, b in zip(keys, keys[1:] + [None]):
                ta = anchors[a]
                if lo < ta <= T:
                    sent_n += 1
                    ontime += a in got
                if b is None:
                    break
                tb = anchors[b]
                for k in range(1, b - a):           # missing sequence numbers: send time interpolated
                    tk = ta + (tb - ta) * k / (b - a)
                    if lo < tk <= T:
                        sent_n += 1
            r['tf_sent_win'], r['tf_ontime_win'] = sent_n, ontime
            r['tf_pdr_ot'] = 100.0 * ontime / sent_n if sent_n else None
        else:
            r['tf_sent_win'] = r['tf_ontime_win'] = 0
            r['tf_pdr_ot'] = None
        # --- where a silence comes from
        tf_recent = last_rx is not None and T - last_rx <= 2.0
        hb_recent = [s for rc, s in hbs if T - rc <= 2.0]
        tq_ok = self.tq is not None and self.tq_t is not None and T - self.tq_t <= 5 and self.tq >= 200
        if not tf_recent:
            if hb_recent and hbs and len({s for rc, s in hbs if T - rc <= 4.0}) == 1:
                r['source'] = 'ROVER'                  # heartbeats arrive, TF sequence not moving
            elif tq_ok:
                r['source'] = 'OFF'                    # good route, nothing sent: stack not running
            else:
                r['source'] = 'LINK'
                if r['tf_pdr_ot'] is None or r['tf_sent_win'] == 0:
                    r['tf_pdr_ot'] = 0.0               # the rover was sending; nothing came through
        r['tq'] = self.tq if (self.tq_t is not None and T - self.tq_t <= 5) else None
        r['tq_known'] = self.tq_seen
        s = s_terms(r)
        r.update({'s_' + c: s[c] for c in CRITERIA})
        r['q'] = q_of(s) if r['source'] in ('ok', 'LINK') else None
        return r


HARD = ('TF_LAT', 'TF_PDR', 'MAP_LAT')
WARN_CONDS = ('Q_WARN', 'MAP_AGE') + HARD       # each of these can make the level WARNING
TEXT = {'Q_WATCH': 'Q below %.2f' % THRESH['q_watch'], 'TQ_WATCH': 'TQ below %d' % THRESH['tq_watch'],
        'Q_WARN': 'Q below %.2f' % THRESH['q_warn'],
        'TF_LAT': 'TF latency p95 above %d ms' % THRESH['tf_lat_p95_ms'],
        'TF_PDR': 'on-time TF PDR below %d %%' % THRESH['tf_pdr_ot'],
        'MAP_LAT': 'map latency above %d ms' % THRESH['map_lat_ms'],
        'MAP_AGE': 'no map for %.0f s' % THRESH['map_age_s'],
        'DEPLOY': 'WARNING for %d s in a row: deploy the relay' % DEPLOY_AFTER_S,
        'ROVER': 'the rover publishes no TF (heartbeats arrive): rover-side stall, not the link',
        'OFF': 'nothing sent, route good: rover stack not running'}


class WarningState:
    """Levels OK < WATCH < WARNING < DEPLOY (+ ROVER / OFF when the silence is not the link).
    A condition must hold PERSIST_WATCH_S (WATCH ones) or PERSIST_S (the others) seconds in a row to become
    active (MAP_AGE: at once), and be clear CLEAR_S seconds in a row to end.
    WATCH   = Q < q_watch, or TQ < tq_watch, or any one condition below (early, long lead)
    WARNING = Q < q_warn, or map age > map_age_s, or 2 or more hard limits at the same time (no TQ)
    DEPLOY  = WARNING for DEPLOY_AFTER_S seconds in a row (user's rule 24 Dec, replaces map age > 7 s at once)"""

    def __init__(self):
        self.count = collections.defaultdict(int)
        self.clear = collections.defaultdict(int)
        self.active = set()
        self.warn_run = 0                     # seconds in a row at WARNING (or DEPLOY)

    @staticmethod
    def conditions(r):
        t = THRESH
        if r['source'] in ('ROVER', 'OFF'):
            return {r['source']: True}
        q, tq, known = r.get('q'), r.get('tq'), r.get('tq_known', False)
        return {
            'Q_WATCH': q is not None and q < t['q_watch'],
            'TQ_WATCH': known and (tq is None or tq < t['tq_watch']),
            'Q_WARN': q is not None and q < t['q_warn'],
            'TF_LAT': r.get('tf_lat_p95_ms') is not None and r['tf_lat_p95_ms'] > t['tf_lat_p95_ms'],
            'TF_PDR': r.get('tf_pdr_ot') is not None and r['tf_pdr_ot'] < t['tf_pdr_ot'],
            'MAP_LAT': r.get('map_lat_ms') is not None and r['map_lat_ms'] > t['map_lat_ms'],
            'MAP_AGE': r.get('map_age_s') is not None and r['map_age_s'] > t['map_age_s'],
        }

    def update(self, r):
        """-> (level, raised, cleared) for one second."""
        cond = self.conditions(r)
        raised, cleared = [], []
        for name in set(cond) | set(self.active):
            if cond.get(name, False):
                self.count[name] += 1
                self.clear[name] = 0
                need = {'MAP_AGE': 1, 'ROVER': 2, 'OFF': 2, 'Q_WATCH': PERSIST_WATCH_S,
                        'TQ_WATCH': PERSIST_WATCH_S}.get(name, PERSIST_S)
                if name not in self.active and self.count[name] >= need:
                    self.active.add(name)
                    raised.append(name)
            else:
                self.count[name] = 0
                if name in self.active:
                    self.clear[name] += 1
                    if self.clear[name] >= (1 if name in ('ROVER', 'OFF') else CLEAR_S):
                        self.active.discard(name)
                        cleared.append(name)
        a = self.active
        warning = 'Q_WARN' in a or 'MAP_AGE' in a or len(a & set(HARD)) >= 2
        silent = 'ROVER' in a or 'OFF' in a     # the rover stopped sending: not the link, never DEPLOY
        was_deploy = self.warn_run >= DEPLOY_AFTER_S
        self.warn_run = self.warn_run + 1 if warning and not silent else 0
        deploy = self.warn_run >= DEPLOY_AFTER_S
        if deploy and not was_deploy:
            raised.append('DEPLOY')
        elif was_deploy and not deploy:
            cleared.append('DEPLOY')
        if silent:
            level = 'ROVER' if 'ROVER' in a else 'OFF'
        elif deploy:
            level = 'DEPLOY'
        elif warning:
            level = 'WARNING'
        elif a:
            level = 'WATCH'
        else:
            level = 'OK'
        return level, raised, cleared


def replay(log_path, t0, t1, step=1.0, times=None):
    """Rows for every second in [t0, t1] (or at the given sorted times) from a black-box log: the offline
    result is the live computation, fed the same lines in the same order."""
    times = list(times) if times is not None else [t0 + i * step for i in range(int((t1 - t0) / step) + 1)]
    q, rows, i = Quality(), [], 0
    replay.arrivals = []
    with open(log_path, errors='replace') as fh:
        for line in fh:
            if i >= len(times):
                break
            if 'BLACK BOX LOG OPENED' in line:     # receiver restarted: start from nothing
                replay.arrivals += q.map_arrivals
                q = Quality()
            t = q.feed(line)
            if t is None or t < times[0] - 120:
                continue
            while i < len(times) and t > times[i]:
                rows.append(q.row(times[i]))
                i += 1
    while i < len(times):
        rows.append(q.row(times[i]))
        i += 1
    replay.arrivals += q.map_arrivals            # map arrival times seen (for gap_score)
    return rows
