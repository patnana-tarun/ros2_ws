#!/usr/bin/env python3
"""ON-TIME PDR (user's rule, 2026-12-22): a message counts as delivered in a row's window only if it ARRIVED
inside that window. A late message is lost for the window it was sent in.

For a row at time T with window (T - span, T] (span = the row's span_sec, the receiver's rolling window):
  sent    = messages the Pi SENT in (T - span, T]  (by their send time, Pi clock, chrony-synced)
  on time = those of them that arrived at the laptop by T
  PDR     = on time / sent * 100      (blank when nothing was sent in the window)

Source: the receiver's black-box log (tf_blackbox_hops.log, its [MESH_RX] lines: seq, sent_time, recv_time
of every message it took in). A message that never arrived has no send time in the log: it is taken from its
sequence number, between the send times of the received messages around it (TF and map sequence numbers
count up by 1 per message sent). A sequence number that goes down = the relay restarted (new session).

Differs from the receiver's own PDR (tf_pdr_percent, kept unchanged): that one counts against the sender's
status messages, which travel over the same link, and counts a late message as delivered.
If the Pi sends nothing (a stall on the rover), nothing is expected and the PDR is blank, not 0.

Usage alone (re-score a recording): ontime_pdr.py MERGED.csv [BLACKBOX.log]   -> rewrites MERGED.csv"""
import bisect, csv, math, os, re, sys

COLS = ['tf_sent_win', 'tf_ontime_win', 'tf_pdr_ontime_percent',
        'map_sent_win', 'map_ontime_win', 'map_pdr_ontime_percent', 'pdr_ontime_percent']
RX = re.compile(r'\[MESH_RX\] (tf|map) seq=(\d+) sent_time=([\d.]+) recv_time=([\d.]+)')


def read_log(path, t0, t1):
    """{'tf': [(seq, sent, recv)], 'map': [...]} for messages received in [t0, t1], in arrival order."""
    out = {'tf': [], 'map': []}
    with open(path, errors='replace') as fh:
        for line in fh:
            if '[MESH_RX]' not in line:
                continue
            m = RX.search(line)
            if m and t0 <= float(m.group(4)) <= t1:
                out[m.group(1)].append((int(m.group(2)), float(m.group(3)), float(m.group(4))))
    return out


def expand(msgs):
    """Every message SENT, received or not: sorted list of (send_time, recv_time or inf)."""
    msgs = sorted(msgs, key=lambda x: x[1])                 # by send time
    segs, cur = [], []
    for m in msgs:                                         # new segment when the sequence goes down
        if cur and m[0] < cur[-1][0]:
            segs.append(cur)
            cur = []
        cur.append(m)
    if cur:
        segs.append(cur)
    out = []
    for seg in segs:
        seg.sort()
        for (s0, a0, r0), (s1, a1, _) in zip(seg, seg[1:]):
            out.append((a0, r0))
            for k in range(1, s1 - s0):                    # lost: send time from the sequence number
                out.append((a0 + (a1 - a0) * k / (s1 - s0), math.inf))
        out.append((seg[-1][1], seg[-1][2]))
    out.sort()
    return out


def add_columns(rows, log_path):
    """Add COLS to each merged row (dicts with 'timestamp' and 'span_sec'). Returns rows changed."""
    if not rows or not log_path or not os.path.exists(log_path):
        return 0
    ts = [float(r['timestamp']) for r in rows]
    log = read_log(log_path, min(ts) - 120, max(ts) + 5)
    sent = {k: expand(v) for k, v in log.items()}
    times = {k: [s for s, _ in v] for k, v in sent.items()}
    n = 0
    for r, T in zip(rows, ts):
        span = float(r.get('span_sec') or 6.0)
        tot_s = tot_o = 0
        for k in ('tf', 'map'):
            lo, hi = bisect.bisect_right(times[k], T - span), bisect.bisect_right(times[k], T)
            s = hi - lo
            o = sum(1 for _, rcv in sent[k][lo:hi] if rcv <= T)
            r[k + '_sent_win'], r[k + '_ontime_win'] = s, o
            r[k + '_pdr_ontime_percent'] = '%.2f' % (100.0 * o / s) if s else ''
            tot_s, tot_o = tot_s + s, tot_o + o
        r['pdr_ontime_percent'] = '%.2f' % (100.0 * tot_o / tot_s) if tot_s else ''
        n += 1
    return n


if __name__ == '__main__':
    merged = sys.argv[1]
    log = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(merged)),
                                                             'tf_blackbox_hops.log')
    with open(merged) as fh:
        rd = csv.DictReader(fh)
        head, rows = rd.fieldnames, list(rd)
    print('%d rows given on-time PDR from %s' % (add_columns(rows, log), log))
    head = head + [c for c in COLS if c not in head]
    with open(merged, 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=head, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
