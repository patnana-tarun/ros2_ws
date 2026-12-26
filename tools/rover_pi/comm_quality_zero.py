#!/usr/bin/env python3
"""COMMUNICATION QUALITY for the Pi Zero 2W relay (2026-12-25). Two scores and two levels next to the
unchanged QUALITY v2 of comm_quality.py (imported, never changed: the Pi 4 setup keeps working as before).

Why a separate score: with the Pi Zero 2W as relay the link does not get slow, it LOSES maps (a map is
~46 frames; node1 -> laptop loses ~18 % of frames, so most maps are lost while TF is fine). Latency and TQ
stay good, so they cannot see it. Fitted on merged_20261225_164458 (Pi Zero run, one outage at 16:48:23).

Q-ZERO4  the same 4 metrics as v2 (TF latency p95, on-time TF PDR, map latency, map gap), the same scales
         (comm_quality.s_terms), Pi Zero weights.
Q-BEST4  the 4 metrics that predict map loss best in the Pi Zero data:
           map_dr        map delivery ratio %: maps the rover SENT in the last DR_WINDOW_S s (send times from
                         received maps and from the rover's map heartbeats) that ARRIVED. 100 -> 40 %
           map_age_s     time since the last map arrival. 3.5 -> 12 s
           tf_pdr_ot     on-time TF PDR % (comm_quality). 99 -> 90 %
           tf_gap_ms     longest TF silence in the last 6 s (TF stalls). 150 -> 500 ms
Weights: CRITIC, Entropy, MEREC from the data, AHP from pairwise judgements, FINAL chosen (see the doc).

Levels (LevelState, same structure as comm_quality.WarningState): OK < WATCH < WARNING < DEPLOY, ROVER/OFF
override everything. A condition must hold `need` s in a row to start and its clear test must hold `clear` s
in a row to end. DEPLOY = WARNING for DEPLOY_AFTER_S s in a row. Changes from v2, against flapping:
  - map age raises WARNING only above 10 s (3 maps missed, not 2) and needs 11 s good to clear: one lucky
    map in an outage (maps every 15-21 s) no longer ends the WARNING;
  - BEST4: MAP_LOSS = 3 or more of the last ~5 maps lost while the newest one is missing too; it ends only
    when the delivery ratio is back at 60 % or more (hysteresis 40 / 60 %).
Q-NEW4 + NODE (2026-12-26/27, after the map fix: 1400-byte pieces + compressed maps, see docs/PiZeroQuality.md):
  Q-NEW4   on-time TF PDR, longest TF silence (6 s), TF latency p95, and the laptop's OWN BATMAN TQ to the rover
           (batctl o: no traffic over the mesh). Fitted on the 3 Pi Zero runs of 26 Dec (CRITIC/Entropy/MEREC/AHP).
           With compressed maps a map is 1-3 frames, so the map metrics no longer warn early; TQ does.
           Level: WATCH Q < 0.75 | WARNING Q < 0.40 or no map for 15 s | DEPLOY = WARNING in 60 % or more of the
           last 20 s | out of DEPLOY after 5 s with Q >= 0.70. It watches the link the rover is on NOW: after the
           drop, the 2-hop link; before the drop it is only the backup for a sudden loss (a corner).
  NODE     the relay cycle (2026-12-27, the user's plan): only the rover and the laptop at first; when the link
           fails, come back, drop a node, wait until it has joined and settled, then move on (and again for the
           next node). From the laptop's own batctl o (which nodes are in the table, TQ to each, the next hop to
           the rover) and the Q-NEW4 level:
             DIRECT     the route to the rover is direct (no node yet, or the rover is near the laptop again)
             COME-BACK  Q-NEW4 WARNING or DEPLOY: come back 2-3 m and drop a node (ends after 15 s Q-NEW4 OK)
             JOINING    a new node appeared: wait (its TQ climbs from ~10 to 250 in ~50 s; the route may switch)
             READY      TQ to the new node >= 240 AND Q-NEW4 OK, both for 10 s in a row: move on
             RELAY      the route to the rover goes through a node
           (DIRECT <-> RELAY only after the new route held ROUTE_HOLD_S = 5 s: no flapping on the way back)
           A node is any originator other than the rover, so a second node works the same way. A node already in
           the table at the start counts as placed. (Replaces the 26 Dec DROP rule, TQ to a carried Pi Zero < 230:
           the node is not carried in the mesh, so that rule never applied.)
Q-ZERO4 and Q-BEST4 stay as they were, as a backup and for comparison.
Printing only: nothing is sent to the rover."""
import bisect, collections, re, statistics
import comm_quality as cq

DR_WINDOW_S = 15.0           # ~5 maps (one every 3 s)
DR_GRACE_S = 2.0             # a map sent less than this long ago is not counted yet (still on its way)
TF_GAP_WINDOW_S = 6.0
CRIT_Z4 = cq.CRITERIA        # ('map_gap', 'map_lat', 'tf_pdr', 'tf_lat')
CRIT_B4 = ('map_dr', 'map_age', 'tf_pdr', 'tf_gap')

# --- weights (fitted 2026-12-25 on merged_20261225_164458, 245 s; AHP CR 0.038 / 0.018)
WEIGHTS_Z4 = {
    'final':   {'tf_lat': 0.10,  'tf_pdr': 0.20,  'map_lat': 0.10,  'map_gap': 0.60},
    'critic':  {'tf_lat': 0.145, 'tf_pdr': 0.162, 'map_lat': 0.389, 'map_gap': 0.303},
    'entropy': {'tf_lat': 0.022, 'tf_pdr': 0.082, 'map_lat': 0.710, 'map_gap': 0.186},
    'merec':   {'tf_lat': 0.279, 'tf_pdr': 0.358, 'map_lat': 0.104, 'map_gap': 0.259},
    'ahp':     {'tf_lat': 0.097, 'tf_pdr': 0.224, 'map_lat': 0.062, 'map_gap': 0.617},
}
WEIGHTS_B4 = {
    'final':   {'map_dr': 0.45,  'map_age': 0.25,  'tf_pdr': 0.15,  'tf_gap': 0.15},
    'critic':  {'map_dr': 0.365, 'map_age': 0.253, 'tf_pdr': 0.134, 'tf_gap': 0.249},
    'entropy': {'map_dr': 0.632, 'map_age': 0.146, 'tf_pdr': 0.064, 'tf_gap': 0.158},
    'merec':   {'map_dr': 0.571, 'map_age': 0.079, 'tf_pdr': 0.196, 'tf_gap': 0.154},
    'ahp':     {'map_dr': 0.492, 'map_age': 0.306, 'tf_pdr': 0.125, 'tf_gap': 0.078},
}
FINAL = 'final'

# --- Q-NEW4 (fitted 2026-12-26 on the 3 Pi Zero runs, 2653 s; AHP CR 0.00). Anchors: S = 1 at the median of
#     clean seconds, S = 0 at the median of bad seconds (TF delivered < 50 % over 3 s, or no map for > 7 s).
CRIT_N4 = ('tf_pdr', 'tf_gap', 'tf_lat', 'tq')
ANCHORS_N4 = {'tf_pdr': (100.0, 7.5), 'tf_gap': (108.0, 1677.0), 'tf_lat': (11.4, 2529.0), 'tq': (186.0, 83.0)}
WEIGHTS_N4 = {
    'final':   {'tf_pdr': 0.181, 'tf_gap': 0.184, 'tf_lat': 0.173, 'tq': 0.462},
    'critic':  {'tf_pdr': 0.172, 'tf_gap': 0.184, 'tf_lat': 0.194, 'tq': 0.451},
    'entropy': {'tf_pdr': 0.225, 'tf_gap': 0.211, 'tf_lat': 0.193, 'tq': 0.371},
    'merec':   {'tf_pdr': 0.160, 'tf_gap': 0.176, 'tf_lat': 0.140, 'tq': 0.524},
    'ahp':     {'tf_pdr': 0.167, 'tf_gap': 0.167, 'tf_lat': 0.167, 'tq': 0.500},
}
THRESH_N4 = {'q_watch': 0.75, 'q_warn': 0.40, 'q_clear': 0.70, 'map_age_s': 15.0}
N4_WINDOW_S = 20             # DEPLOY = WARNING in N4_SHARE of the last N4_WINDOW_S s
N4_SHARE = 0.6
N4_CLEAR_S = 5               # s with Q >= q_clear to leave DEPLOY; s at a lower level to step down
TQ_MAX_AGE_S = 5.0           # a batctl o sample older than this is not used
ZERO_MAC = '2c:cf:67:23:de:00'          # node1, the Pi Zero 2W relay
EXPLORER_MAC = '2c:cf:67:34:1d:9c'
NODE_TQ = 240                           # NODE: TQ to the new node for READY
NODE_SETTLE_S = 10                      # s in a row with TQ >= NODE_TQ and Q-NEW4 OK -> READY
COMEBACK_CLEAR_S = 15                   # s in a row with Q-NEW4 OK to leave COME-BACK
ROUTE_HOLD_S = 5                        # s a new route (direct / through a node) must hold to change DIRECT <-> RELAY
NODE_START_S = 15                       # first s of a run: no COME-BACK (the stream is still starting)
NODE_GONE_S = 30                        # a node out of the table this long is forgotten (back = joining again)
ANCHORS_B4 = {'map_dr': (100.0, 40.0), 'map_age': (3.5, 12.0), 'tf_pdr': (99.0, 90.0), 'tf_gap': (150.0, 500.0)}

# --- level thresholds (s); tuned on the Pi Zero run + replays with maps removed (see the doc)
THRESH_Z4 = {'q_watch': 0.85, 'q_warn': 0.50, 'tq_watch': 150, 'map_age_s': 10.0,
             'tf_lat_p95_ms': 500.0, 'tf_pdr_ot': 80.0, 'map_lat_ms': 2000.0}
THRESH_B4 = {'q_watch': 0.80, 'q_warn': 0.50, 'tq_watch': 150, 'map_age_s': 10.0,
             'dr_watch': 80.0, 'dr_loss': 40.0, 'dr_back': 60.0, 'tf_pdr_ot': 80.0, 'tf_gap_ms': 1000.0}
PERSIST_WATCH_S = 5
PERSIST_S = 3
CLEAR_S = 5
AGE_CLEAR_S = 11             # longer than the good stretch after one lucky map in an outage
DEPLOY_AFTER_S = 10


def lin(x, good, bad):
    return cq.lin(x, good, bad)


def s_b4(r):
    dr = r.get('map_dr')
    age = r.get('map_age_s')
    return {'map_dr': 1.0 if dr is None else lin(dr, *ANCHORS_B4['map_dr']),
            'map_age': 1.0 if age is None else lin(age, *ANCHORS_B4['map_age']),
            'tf_pdr': lin(r.get('tf_pdr_ot') if r.get('tf_pdr_ot') is not None else 0.0, *ANCHORS_B4['tf_pdr']),
            'tf_gap': lin(r.get('tf_gap_ms'), *ANCHORS_B4['tf_gap'])}


def q_w(s, weights, name=None):
    w = weights[name or FINAL]
    w = {c: v for c, v in w.items() if s.get(c) is not None}     # a criterion with no data is left out
    return sum(w[c] * s[c] for c in w) / sum(w.values()) if w else None


def s_n4(r):
    """Q-NEW4 scales. TF values missing = worst (0). TQ: no route to the rover = 0; no batctl reading at all = None
    (left out of Q, the other weights scaled up)."""
    tq = r.get('tq_o_rover')
    return {'tf_pdr': lin(r.get('tf_pdr_ot'), *ANCHORS_N4['tf_pdr']),
            'tf_gap': lin(r.get('tf_gap_ms'), *ANCHORS_N4['tf_gap']),
            'tf_lat': lin(r.get('tf_lat_p95_ms'), *ANCHORS_N4['tf_lat']),
            'tq': None if not r.get('tq_o_known') else (0.0 if tq is None else lin(tq, *ANCHORS_N4['tq']))}


def parse_batctl_o(text):
    """From `batctl o` output (best routes, the lines with *): {'rover': TQ, 'zero': TQ, 'via': next hop to the
    rover ('direct' or a node MAC), 'hop': 1 / 2, 'nodes': {MAC: TQ} for every originator but the rover}; None in a
    field = not in the table. Returns None if the output is not a batctl table."""
    if 'Originator' not in text:
        return None
    out = {'rover': None, 'zero': None, 'via': None, 'hop': None, 'nodes': {}}
    for ln in text.splitlines():
        if '*' not in ln:
            continue
        f = ln.replace('*', ' ').replace('(', ' ').replace(')', ' ').split()
        if len(f) >= 4 and f[2].isdigit():
            mac, tq, nh = f[0].lower(), int(f[2]), f[3].lower()
            if mac == EXPLORER_MAC:
                out['rover'] = tq
                out['via'] = 'direct' if nh == mac else nh
                out['hop'] = 1 if nh == mac else 2
            else:
                out['nodes'][mac] = tq
                if mac == ZERO_MAC:
                    out['zero'] = tq
    return out


class QualityZero(cq.Quality):
    """comm_quality.Quality (all v2 values unchanged) + map delivery ratio, maps missed in a row, longest TF
    silence, and both new scores. Feed the black-box log lines in order, ask row(T)."""

    def __init__(self):
        super().__init__()
        self.m_send = {}          # map seq -> send time (received: rover's sent_time; else heartbeat time)
        self.m_known = {}         # map seq -> time the receiver first knew it was sent
        self.m_recv = {}          # map seq -> receive time
        self.m_hb_max = None
        self.rx_start = None      # first arrival of this run: the receiver logs arrivals only after RUN_START,
                                  # so maps sent before it do not count (they were not lost)
        self.tqo = []             # (time, TQ rover, TQ Pi Zero, next hop to the rover, {node: TQ}) from batctl o

    def add_tq(self, t, rover, zero, via=None, nodes=None):
        """A batctl o sample (live view, or a TQ log in a replay). rover / zero: TQ, or None = not in the table;
        via: 'direct' / node MAC / None = unknown; nodes: {MAC: TQ} (None: from zero alone)."""
        if nodes is None:
            nodes = {} if zero is None else {ZERO_MAC: zero}
        self.tqo.append((t, rover, zero, via, nodes))
        if len(self.tqo) > 600:
            del self.tqo[:300]

    def _tq_at(self, T):
        i = bisect.bisect_right([x[0] for x in self.tqo], T) - 1
        if i < 0 or T - self.tqo[i][0] > TQ_MAX_AGE_S:
            return None
        return self.tqo[i]

    def _reset_maps(self):
        self.m_send.clear(); self.m_known.clear(); self.m_recv.clear(); self.m_hb_max = None

    def feed(self, line):
        if '[RUN_START]' in line:                        # a new run: count deliveries from its first arrival
            hb = self.m_hb_max                           # (keep the heartbeat count: maps sent before the
            self._reset_maps()                           #  start are not marked again as sent)
            self.m_hb_max, self.rx_start = hb, None
        t = super().feed(line)
        m = cq.RX.search(line)
        if m and self.rx_start is None:
            self.rx_start = float(m.group(4))
        if m and m.group(1) == 'map':
            seq, sent, recv = int(m.group(2)), float(m.group(3)), float(m.group(4))
            if self.m_known and seq < max(self.m_known) - 20:
                self._reset_maps()                       # sender restarted: sequence numbers start again
            self.m_send[seq] = sent
            self.m_known[seq] = min(self.m_known.get(seq, recv), recv)
            self.m_recv.setdefault(seq, recv)
            return t
        m = cq.HB.search(line)
        if m and m.group(2) == 'map':
            ht, s = cq._iso(m.group(1)), int(m.group(4))
            if self.m_hb_max is not None and s < self.m_hb_max - 20:
                self._reset_maps()
            lo = s if self.m_hb_max is None else self.m_hb_max + 1
            for k in range(max(lo, s - 50), s + 1):     # every seq up to s was sent by now
                if k not in self.m_known:
                    self.m_known[k], self.m_send[k] = ht, ht
            self.m_hb_max = s if self.m_hb_max is None else max(self.m_hb_max, s)
            if len(self.m_known) > 400:                  # keep the last few minutes
                for k in sorted(self.m_known)[:-200]:
                    for d in (self.m_send, self.m_known, self.m_recv):
                        d.pop(k, None)
        return t

    def row(self, T):
        r = super().row(T)
        # --- map delivery ratio + maps missed in a row (only what the receiver knew by T)
        lo, hi = T - DR_WINDOW_S - DR_GRACE_S, T - DR_GRACE_S
        lo = max(lo, self.rx_start - 0.5) if self.rx_start is not None else hi
        sent = [k for k, kt in self.m_known.items() if kt <= T and lo < self.m_send[k] <= hi]
        got = [k for k in sent if self.m_recv.get(k, T + 1) <= T]
        r['map_sent_dr'], r['map_got_dr'] = len(sent), len(got)
        r['map_dr'] = 100.0 * len(got) / len(sent) if sent else None
        rec = [k for k, rt in self.m_recv.items() if rt <= T]
        last = max(rec) if rec else None
        r['map_miss_run'] = (sum(1 for k, kt in self.m_known.items() if kt <= T and k > last
                                 and lo < self.m_send[k] <= hi) if last is not None else None)
        # --- longest TF silence in the last 6 s (gaps between arrivals, the open gap up to T included)
        a = [rc for rc, _, _, _ in self.tf if rc <= T]
        i = bisect.bisect_right(a, T - TF_GAP_WINDOW_S)
        pts = ([T - TF_GAP_WINDOW_S] if i == 0 else [max(a[i - 1], T - TF_GAP_WINDOW_S)]) + a[i:] + [T]
        r['tf_gap_ms'] = 1000.0 * max(b - x for x, b in zip(pts, pts[1:])) if a else None
        # --- the two scores
        sz = {c: r['s_' + c] for c in CRIT_Z4}
        sb = s_b4(r)
        r.update({'z4s_' + c: sz[c] for c in CRIT_Z4})
        r.update({'b4s_' + c: sb[c] for c in CRIT_B4})
        live = r['source'] in ('ok', 'LINK')
        r['q_zero4'] = q_w(sz, WEIGHTS_Z4) if live else None
        r['q_best4'] = q_w(sb, WEIGHTS_B4) if live else None
        # --- Q-NEW4 (laptop batctl o TQ) and the relay nodes for NODE
        smp = self._tq_at(T)
        r['tq_o_known'] = smp is not None
        r['tq_o_rover'], r['tq_o_zero'], r['tq_o_via'], r['tq_o_nodes'] = smp[1:5] if smp else (None, None, None, {})
        sn = s_n4(r)
        r.update({'n4s_' + c: sn[c] for c in CRIT_N4})
        r['q_new4'] = q_w(sn, WEIGHTS_N4) if live else None
        return r


# ------------------------------------------------------------------------------------------- levels
# kind: watch (only WATCH) | warn (WARNING by itself) | hard (WARNING when 2 or more hard ones are active)
def conds_z4(r):
    t = THRESH_Z4
    q, tq, known = r.get('q_zero4'), r.get('tq'), r.get('tq_known', False)
    age = r.get('map_age_s')
    return {
        'Q_WATCH': q is not None and q < t['q_watch'],
        'TQ_WATCH': known and (tq is None or tq < t['tq_watch']),
        'Q_WARN': q is not None and q < t['q_warn'],
        'MAP_AGE': age is not None and age > t['map_age_s'],
        'TF_LAT': r.get('tf_lat_p95_ms') is not None and r['tf_lat_p95_ms'] > t['tf_lat_p95_ms'],
        'TF_PDR': r.get('tf_pdr_ot') is not None and r['tf_pdr_ot'] < t['tf_pdr_ot'],
        'MAP_LAT': r.get('map_lat_ms') is not None and r['map_lat_ms'] > t['map_lat_ms'],
    }, {}


def conds_b4(r):
    t = THRESH_B4
    q, tq, known = r.get('q_best4'), r.get('tq'), r.get('tq_known', False)
    age, dr, miss = r.get('map_age_s'), r.get('map_dr'), r.get('map_miss_run')
    loss = dr is not None and dr <= t['dr_loss'] and (miss or 0) >= 1
    return {
        'Q_WATCH': q is not None and q < t['q_watch'],
        'TQ_WATCH': known and (tq is None or tq < t['tq_watch']),
        'DR_WATCH': dr is not None and dr < t['dr_watch'],
        'Q_WARN': q is not None and q < t['q_warn'],
        'MAP_AGE': age is not None and age > t['map_age_s'],
        'MAP_LOSS': loss,
        'TF_PDR': r.get('tf_pdr_ot') is not None and r['tf_pdr_ot'] < t['tf_pdr_ot'],
        'TF_GAP': r.get('tf_gap_ms') is not None and r['tf_gap_ms'] > t['tf_gap_ms'],
    }, {'MAP_LOSS': dr is None or dr >= t['dr_back']}          # clear tests that differ from "not raised"


RULES_Z4 = {'Q_WATCH': ('watch', PERSIST_WATCH_S, CLEAR_S), 'TQ_WATCH': ('watch', PERSIST_WATCH_S, CLEAR_S),
            'Q_WARN': ('warn', PERSIST_S, AGE_CLEAR_S), 'MAP_AGE': ('warn', 1, AGE_CLEAR_S),
            'TF_LAT': ('hard', PERSIST_S, CLEAR_S), 'TF_PDR': ('hard', PERSIST_S, CLEAR_S),
            'MAP_LAT': ('hard', PERSIST_S, CLEAR_S)}
RULES_B4 = {'Q_WATCH': ('watch', PERSIST_WATCH_S, CLEAR_S), 'TQ_WATCH': ('watch', PERSIST_WATCH_S, CLEAR_S),
            'DR_WATCH': ('watch', PERSIST_S, CLEAR_S),
            'Q_WARN': ('warn', PERSIST_S, AGE_CLEAR_S), 'MAP_AGE': ('warn', 1, AGE_CLEAR_S),
            'MAP_LOSS': ('warn', 1, CLEAR_S),
            'TF_PDR': ('hard', PERSIST_S, CLEAR_S), 'TF_GAP': ('hard', PERSIST_S, CLEAR_S)}
SILENT = {'ROVER': ('silent', 2, 1), 'OFF': ('silent', 2, 1)}

TEXT_Z4 = {'Q_WATCH': 'Q-ZERO4 below %.2f' % THRESH_Z4['q_watch'], 'TQ_WATCH': 'TQ below %d' % THRESH_Z4['tq_watch'],
           'Q_WARN': 'Q-ZERO4 below %.2f' % THRESH_Z4['q_warn'],
           'MAP_AGE': 'no map for %.0f s' % THRESH_Z4['map_age_s'],
           'TF_LAT': 'TF latency p95 above %d ms' % THRESH_Z4['tf_lat_p95_ms'],
           'TF_PDR': 'on-time TF PDR below %d %%' % THRESH_Z4['tf_pdr_ot'],
           'MAP_LAT': 'map latency above %d ms' % THRESH_Z4['map_lat_ms']}
TEXT_B4 = {'Q_WATCH': 'Q-BEST4 below %.2f' % THRESH_B4['q_watch'], 'TQ_WATCH': 'TQ below %d' % THRESH_B4['tq_watch'],
           'DR_WATCH': 'map delivery below %d %%' % THRESH_B4['dr_watch'],
           'Q_WARN': 'Q-BEST4 below %.2f' % THRESH_B4['q_warn'],
           'MAP_AGE': 'no map for %.0f s' % THRESH_B4['map_age_s'],
           'MAP_LOSS': 'map delivery %d %% or less and the newest map missing (ends at %d %%)'
                       % (THRESH_B4['dr_loss'], THRESH_B4['dr_back']),
           'TF_PDR': 'on-time TF PDR below %d %%' % THRESH_B4['tf_pdr_ot'],
           'TF_GAP': 'TF silent for more than %d ms' % THRESH_B4['tf_gap_ms']}
for _d in (TEXT_Z4, TEXT_B4):
    _d.update({'DEPLOY': 'WARNING for %d s in a row: deploy the relay' % DEPLOY_AFTER_S,
               'ROVER': cq.TEXT['ROVER'], 'OFF': cq.TEXT['OFF']})


class LevelState:
    """One level machine (Q-ZERO4 or Q-BEST4). update(row) -> (level, raised, cleared)."""

    def __init__(self, conds, rules, deploy_after=DEPLOY_AFTER_S):
        self.conds, self.rules, self.deploy_after = conds, dict(rules, **SILENT), deploy_after
        self.count = collections.defaultdict(int)
        self.clear = collections.defaultdict(int)
        self.active = set()
        self.warn_run = 0

    def kind(self, name):
        return self.rules[name][0]

    def update(self, r):
        if r['source'] in ('ROVER', 'OFF'):
            cond, ok = {r['source']: True}, {}
        else:
            cond, ok = self.conds(r)
        raised, cleared = [], []
        for name in set(cond) | set(self.active):
            kind, need, clr = self.rules[name]
            on = cond.get(name, False)
            if on:
                self.count[name] += 1
                self.clear[name] = 0
                if name not in self.active and self.count[name] >= need:
                    self.active.add(name)
                    raised.append(name)
            else:
                self.count[name] = 0
                if name in self.active:
                    good = ok.get(name, True) if name in cond else True
                    self.clear[name] = self.clear[name] + 1 if good else 0
                    if self.clear[name] >= clr:
                        self.active.discard(name)
                        cleared.append(name)
        a = self.active
        warning = any(self.kind(n) == 'warn' for n in a) or sum(self.kind(n) == 'hard' for n in a) >= 2
        silent = 'ROVER' in a or 'OFF' in a
        was = self.warn_run >= self.deploy_after
        self.warn_run = self.warn_run + 1 if warning and not silent else 0
        deploy = self.warn_run >= self.deploy_after
        if deploy and not was:
            raised.append('DEPLOY')
        elif was and not deploy:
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

    def is_warn_cond(self, name):
        return self.rules.get(name, ('watch',))[0] in ('warn', 'hard')


def zero4_state():
    return LevelState(conds_z4, RULES_Z4)


def best4_state():
    return LevelState(conds_b4, RULES_B4)


class N4State:
    """Q-NEW4 level. update(row) -> (level, raised, cleared). WARNING in N4_SHARE of the last N4_WINDOW_S s ->
    DEPLOY; out of DEPLOY after N4_CLEAR_S s with Q >= q_clear and a map in the last 15 s; a lower level only
    after N4_CLEAR_S s there; a higher level at once."""
    ORDER = ('OK', 'WATCH', 'WARNING', 'DEPLOY')

    def __init__(self):
        self.level, self.hist, self.good, self.active = 'OK', [], 0, set()

    def is_warn_cond(self, name):
        return name in ('Q_WARN', 'MAP_AGE')

    def update(self, r):
        t = THRESH_N4
        before = set(self.active)
        if r['source'] in ('ROVER', 'OFF'):
            self.active = {r['source']}
            self.hist, self.good = [], 0
            level = r['source']
        else:
            q, age = r.get('q_new4'), r.get('map_age_s')
            c = {'Q_WATCH': q is not None and q < t['q_watch'], 'Q_WARN': q is not None and q < t['q_warn'],
                 'MAP_AGE': age is not None and age >= t['map_age_s']}
            raw = 'WARNING' if (c['Q_WARN'] or c['MAP_AGE']) else ('WATCH' if c['Q_WATCH'] else 'OK')
            self.hist = (self.hist + [raw == 'WARNING'])[-N4_WINDOW_S:]
            full = len(self.hist) >= N4_WINDOW_S
            lv = self.level if self.level in self.ORDER else 'OK'
            if lv == 'DEPLOY':
                ok = q is not None and q >= t['q_clear'] and not c['MAP_AGE']
                self.good = self.good + 1 if ok else 0
                if self.good >= N4_CLEAR_S:
                    lv, self.good, self.hist = 'WATCH', 0, []
            elif full and sum(self.hist) >= N4_SHARE * N4_WINDOW_S:
                lv, self.good = 'DEPLOY', 0
            elif self.ORDER.index(raw) >= self.ORDER.index(lv):
                lv, self.good = raw, 0
            else:
                self.good += 1
                if self.good >= N4_CLEAR_S:
                    lv, self.good = raw, 0
            level = lv
            self.active = {k for k, v in c.items() if v} | ({'DEPLOY'} if lv == 'DEPLOY' else set())
        self.level = level
        return level, sorted(self.active - before), sorted(before - self.active)


class NodeState:
    """The relay cycle (see the docstring): DIRECT / COME-BACK / JOINING / READY / RELAY.
    update(row, n4_level) -> (state, changed). .node = the MAC of the node joining / last joined."""
    STATES = ('DIRECT', 'COME-BACK', 'JOINING', 'READY', 'RELAY')

    def __init__(self):
        self.state, self.node, self.seen = 'DIRECT', None, {}     # seen: MAC -> last time in the table
        self.good = self.ok = self.hold = 0
        self.route = self.route_raw = None          # 'DIRECT' / 'RELAY' after ROUTE_HOLD_S; the last raw one
        self.started, self.n = False, 0

    def update(self, r, n4):
        before = self.state
        if not r.get('tq_o_known'):                 # no batctl reading: keep the state
            return self.state, False
        t, nodes, via = r['t'], r.get('tq_o_nodes') or {}, r.get('tq_o_via')
        self.n += 1
        for m in [m for m, ts in self.seen.items() if m not in nodes and t - ts > NODE_GONE_S]:
            del self.seen[m]
        new = [m for m in nodes if m not in self.seen]
        for m in nodes:
            self.seen[m] = t
        if not self.started:                        # nodes there at the start are placed nodes, not joining
            self.started, new = True, []
        if new:
            self.state, self.node, self.good = 'JOINING', new[0], 0
        elif self.state == 'JOINING' and self.node in nodes:
            self.good = self.good + 1 if nodes[self.node] >= NODE_TQ and n4 == 'OK' else 0
            if self.good >= NODE_SETTLE_S:
                self.state = 'READY'
        else:                                       # (also: the joining node left the table)
            raw = 'RELAY' if via is not None and via != 'direct' and via in nodes else 'DIRECT'
            self.hold = self.hold + 1 if raw == self.route_raw else 1
            self.route_raw = raw
            if self.route is None or self.hold >= ROUTE_HOLD_S:
                self.route = raw
            rest = 'READY' if self.state == 'READY' and self.route == 'DIRECT' else self.route
            if n4 in ('WARNING', 'DEPLOY') and self.n > NODE_START_S:
                self.state, self.ok = 'COME-BACK', 0
            elif self.state == 'COME-BACK':
                self.ok = self.ok + 1 if n4 == 'OK' else 0
                if self.ok >= COMEBACK_CLEAR_S:
                    self.state = rest
            else:
                self.state = rest
        return self.state, self.state != before


TEXT_N4 = {'Q_WATCH': 'Q-NEW4 below %.2f' % THRESH_N4['q_watch'],
           'Q_WARN': 'Q-NEW4 below %.2f' % THRESH_N4['q_warn'],
           'MAP_AGE': 'no map for %.0f s' % THRESH_N4['map_age_s'],
           'DEPLOY': 'WARNING in %d %% of the last %d s: link failing' % (N4_SHARE * 100, N4_WINDOW_S),
           'ROVER': cq.TEXT['ROVER'], 'OFF': cq.TEXT['OFF']}
TEXT_NODE = {'DIRECT': 'route to the rover is direct (rover <-> laptop)',
             'COME-BACK': 'link failing: COME BACK 2-3 m and DROP A NODE',
             'JOINING': 'new node %s joining: WAIT, do not move',
             'READY': 'node settled (TQ >= %d and Q-NEW4 OK for %d s): MOVE ON' % (NODE_TQ, NODE_SETTLE_S),
             'RELAY': 'route to the rover through node %s'}


def node_text(st):
    t = TEXT_NODE[st.state]
    return t % st.node if '%s' in t else t

def replay(log_path, times, tq=None):
    """Rows (QualityZero) at the given sorted times from a black-box log, the live computation offline.
    tq: optional [(time, TQ rover, TQ Pi Zero, next hop to the rover, {node: TQ})] batctl o samples (read_tq)."""
    times = list(times)
    q, rows, i = QualityZero(), [], 0
    tq = sorted(tq or [], key=lambda x: x[0])
    q.tqo = list(tq)
    replay.arrivals = []
    with open(log_path, errors='replace') as fh:
        for line in fh:
            if i >= len(times):
                break
            if 'BLACK BOX LOG OPENED' in line:          # receiver restarted: start from nothing
                replay.arrivals += q.map_arrivals
                q = QualityZero()
                q.tqo = list(tq)
            t = q.feed(line)
            if t is None or t < times[0] - 120:
                continue
            while i < len(times) and t > times[i]:
                rows.append(q.row(times[i]))
                i += 1
    while i < len(times):
        rows.append(q.row(times[i]))
        i += 1
    replay.arrivals += q.map_arrivals
    return rows


def read_tq(path):
    """TQ log of tq_logger_zero.py (time,tq_rover,tq_zero[,rover_via,nodes]; empty = not in the table; nodes =
    MAC=TQ|MAC=TQ), or a node-capture folder (laptop/counters.csv tq_rover + rover_via, zero/counters.csv
    tq_laptop = the Pi Zero's own view of the same link). Returns [(t, rover, zero, via, nodes)]."""
    import csv, os

    def num(x):
        try:
            return int(float(x))
        except (TypeError, ValueError):
            return None

    def nodes_of(x, zero):
        if x.get('nodes') is None:                  # old log: the Pi Zero only
            return {} if zero is None else {ZERO_MAC: zero}
        return {k: int(v) for k, v in (p.split('=') for p in x['nodes'].split('|') if '=' in p)}
    if os.path.isdir(path):
        lap = {int(float(x['time'])): (num(x['tq_rover']), (x.get('rover_via') or '').lower() or None)
               for x in csv.DictReader(open(os.path.join(path, 'laptop', 'counters.csv')))}
        zf = os.path.join(path, 'zero', 'counters.csv')
        zr = {int(float(x['time'])): num(x['tq_laptop']) for x in csv.DictReader(open(zf))} if os.path.exists(zf) else {}
        out = []
        for t, (v, via) in sorted(lap.items()):
            z = zr.get(t, zr.get(t - 1))
            out.append((float(t), v, z, via, {} if z is None else {ZERO_MAC: z}))
        return out
    out = []
    for x in csv.DictReader(open(path)):
        z = num(x['tq_zero'])
        out.append((float(x['time']), num(x['tq_rover']), z, (x.get('rover_via') or '').lower() or None,
                    nodes_of(x, z)))
    return out


def episodes(levels, name='DEPLOY'):
    """Lengths (s) of the runs of `name` in a per-second level list."""
    out, n = [], 0
    for lv in levels + [None]:
        if lv == name:
            n += 1
        elif n:
            out.append(n)
            n = 0
    return out


def run_summary(rows, levels_z4, levels_b4, arrivals):
    """Run-level text for score.txt: mean S per criterion, Q per weight set, levels, changes, DEPLOY episodes."""
    ok = [i for i, r in enumerate(rows) if r['source'] in ('ok', 'LINK')]
    if not ok:
        return 'Q-ZERO4 / Q-BEST4: no seconds with the sender running\n', {}
    sz = {c: statistics.mean(rows[i]['z4s_' + c] for i in ok) for c in CRIT_Z4}
    sz['map_gap'] = cq.gap_score(arrivals, rows[0]['t'], rows[-1]['t'])
    sb = {c: statistics.mean(rows[i]['b4s_' + c] for i in ok) for c in CRIT_B4}
    out = {}
    txt = ''
    for tag, s, W, lv in (('Q-ZERO4', sz, WEIGHTS_Z4, levels_z4), ('Q-BEST4', sb, WEIGHTS_B4, levels_b4)):
        Q = {n: q_w(s, W, n) for n in W}
        secs = {k: lv.count(k) for k in ('OK', 'WATCH', 'WARNING', 'DEPLOY', 'ROVER', 'OFF')}
        changes = sum(a != b for a, b in zip(lv, lv[1:]))
        dep = episodes(lv)
        out[tag] = dict(S=s, Q=Q, levels=secs, level_changes=changes, deploy_episodes_s=dep)
        txt += ('%s (%s; %d s with the sender running):\n  S %s\n  Q %s\n  seconds per level: %s\n'
                '  level changes %d | DEPLOY episodes %d, lengths %s s\n'
                % (tag, ', '.join(s), len(ok), '  '.join('%s %.2f' % kv for kv in s.items()),
                   '  '.join('%s %.3f' % (n.upper() if n == FINAL else n, v) for n, v in Q.items()),
                   '  '.join('%s %d' % kv for kv in secs.items()), changes, len(dep), dep))
    return txt, out


CSV_COLS = (['zb_map_dr', 'zb_map_sent_dr', 'zb_map_got_dr', 'zb_map_miss_run', 'zb_tf_gap_ms']
            + ['z4_s_' + c for c in CRIT_Z4] + ['z4_q_' + n for n in WEIGHTS_Z4] + ['z4_level']
            + ['b4_s_' + c for c in CRIT_B4] + ['b4_q_' + n for n in WEIGHTS_B4] + ['b4_level'])


def csv_values(r, lz, lb):
    """The CSV_COLS values of one row."""
    f = lambda v, fmt: '' if v is None else fmt % v
    live = r['source'] in ('ok', 'LINK')
    x = {'zb_map_dr': f(r['map_dr'], '%.1f'), 'zb_map_sent_dr': r['map_sent_dr'], 'zb_map_got_dr': r['map_got_dr'],
         'zb_map_miss_run': f(r['map_miss_run'], '%d'), 'zb_tf_gap_ms': f(r['tf_gap_ms'], '%.0f'),
         'z4_level': lz, 'b4_level': lb}
    sz = {c: r['z4s_' + c] for c in CRIT_Z4}
    sb = {c: r['b4s_' + c] for c in CRIT_B4}
    for c in CRIT_Z4:
        x['z4_s_' + c] = '%.3f' % sz[c]
    for c in CRIT_B4:
        x['b4_s_' + c] = '%.3f' % sb[c]
    for n in WEIGHTS_Z4:
        x['z4_q_' + n] = '%.3f' % q_w(sz, WEIGHTS_Z4, n) if live else ''
    for n in WEIGHTS_B4:
        x['b4_q_' + n] = '%.3f' % q_w(sb, WEIGHTS_B4, n) if live else ''
    return x


# ------------------------------------------------------------------- Q-NEW4 + NODE: CSV and run summary
CSV_COLS_N4 = (['n4_tq_rover', 'n4_tq_zero', 'n4_rover_via', 'n4_nodes'] + ['n4_s_' + c for c in CRIT_N4]
               + ['n4_q_' + n for n in WEIGHTS_N4] + ['n4_level', 'node_state'])


def csv_values_n4(r, ln, node):
    """The CSV_COLS_N4 values of one row (all weight sets: only the CSV has them, the live view shows FINAL)."""
    f = lambda v, fmt: '' if v is None else fmt % v
    live = r['source'] in ('ok', 'LINK')
    sn = {c: r['n4s_' + c] for c in CRIT_N4}
    x = {'n4_tq_rover': f(r['tq_o_rover'], '%d'), 'n4_tq_zero': f(r['tq_o_zero'], '%d'),
         'n4_rover_via': r.get('tq_o_via') or '', 'n4_nodes': '|'.join('%s=%d' % kv for kv in
                                                                       sorted((r.get('tq_o_nodes') or {}).items())),
         'n4_level': ln, 'node_state': node}
    for c in CRIT_N4:
        x['n4_s_' + c] = f(sn[c], '%.3f')
    for n in WEIGHTS_N4:
        x['n4_q_' + n] = f(q_w(sn, WEIGHTS_N4, n), '%.3f') if live else ''
    return x


def run_summary_n4(rows, levels, nodes, dist=None):
    """score.txt text + JSON for Q-NEW4 and NODE. nodes: per-row NODE state; dist: per-row SLAM distance or None."""
    import time as _t
    ok = [i for i, r in enumerate(rows) if r['source'] in ('ok', 'LINK')]
    if not ok:
        return 'Q-NEW4: no seconds with the sender running\n', {}
    s = {}
    for c in CRIT_N4:
        v = [rows[i]['n4s_' + c] for i in ok if rows[i]['n4s_' + c] is not None]
        s[c] = statistics.mean(v) if v else None
    Q = {n: q_w(s, WEIGHTS_N4, n) for n in WEIGHTS_N4}
    secs = {k: levels.count(k) for k in ('OK', 'WATCH', 'WARNING', 'DEPLOY', 'ROVER', 'OFF')}
    changes = sum(a != b for a, b in zip(levels, levels[1:]))
    dep = episodes(levels)
    hms = lambda i: _t.strftime('%H:%M:%S', _t.localtime(rows[i]['t']))
    steps, js, join_i = [], [], None
    for i in range(1, len(nodes)):
        if nodes[i] != nodes[i - 1]:
            d = None if not dist else dist[i]
            extra = ''
            if nodes[i] == 'JOINING':
                join_i = i
            elif nodes[i] == 'READY' and join_i is not None:
                extra = ' (settled in %d s)' % (i - join_i)
                join_i = None
            steps.append('    %s  %-9s -> %-9s%s%s' % (hms(i), nodes[i - 1], nodes[i],
                                                       '' if d is None else '  SLAM %.1f m' % d, extra))
            js.append(dict(row=i, frm=nodes[i - 1], to=nodes[i], slam_m=d))
    nsec = {k: nodes.count(k) for k in NodeState.STATES}
    txt = ('Q-NEW4 (TF on-time PDR, TF silence, TF latency p95, laptop batctl o TQ; %d s with the sender running):\n'
           '  S %s\n  Q %s\n  seconds per level: %s\n  level changes %d | DEPLOY episodes %d, lengths %s s\n'
           'NODE (relay cycle: DIRECT -> COME-BACK -> JOINING -> READY -> RELAY): seconds %s\n%s\n'
           % (len(ok), '  '.join('%s %s' % (c, '-' if v is None else '%.2f' % v) for c, v in s.items()),
              '  '.join('%s %s' % (n.upper() if n == FINAL else n, '-' if v is None else '%.3f' % v) for n, v in Q.items()),
              '  '.join('%s %d' % kv for kv in secs.items()), changes, len(dep), dep,
              '  '.join('%s %d' % kv for kv in nsec.items()), '\n'.join(steps) if steps else '    (no change)'))
    return txt, {'Q-NEW4': dict(S=s, Q=Q, levels=secs, level_changes=changes, deploy_episodes_s=dep),
                 'NODE': dict(seconds=nsec, changes=js)}
