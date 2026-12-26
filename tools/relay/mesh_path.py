#!/usr/bin/env python3
"""MESH PATH (laptop): follows every frame through the captures of one mesh_capture.sh recording and says
WHERE it was lost.   Usage: mesh_path.py RECORDING_DIR [--from HH:MM:SS --to HH:MM:SS]
RECORDING_DIR has rover/, relay/, zero/, laptop/ (node_capture.sh folders). A missing node is skipped.
Two relays: relay = nodepi1 (Pi 4), zero = node1 (Pi Zero 2 W). Each frame is followed through the relay that
the sender picked as next hop (BATMAN chooses per frame); column "via" / next_hop says which one.

A frame is the same bytes at every node (BATMAN payload, TTL ignored), so it is matched across the captures:
  sent      the rover's capture shows it leaving (towards the laptop, any next hop)
  at relay  the relay received it          (missing = LOST ON HOP 1, rover -> relay, on the air)
  relayed   the relay sent it on           (received but not sent on = DROPPED IN THE RELAY, its queue)
  at laptop the laptop received it         (relayed but missing = LOST ON HOP 2, relay -> laptop, on the air)
  direct    the laptop got it straight from the rover (the direct path is not fully blocked)
The same for the other direction (laptop -> rover: DDS acknowledgements, ...).
Only first transmissions are seen: Wi-Fi retries are inside the driver and invisible; a frame counts as lost
on the air only when all its retries failed. Map MESSAGES: a map is lost if any one of its frames is lost.
Delays: per hop, corrected by the clock offset (the smallest delay of the hop is taken as ~1 ms airtime).
Writes RECORDING_DIR/path_frames.csv (every rover->laptop frame and how far it got) and path_maps.csv."""
import collections, csv, math, os, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relay_analyze as ra

RELAYS = ('relay', 'zero')   # capture folders of relay nodes
T_FRAME = 2.0          # a frame must reach the next node within this time (s) to count as the same one


def q(v, p):
    if not v:
        return math.nan
    v = sorted(v)
    return v[min(len(v) - 1, int(p * (len(v) - 1) + 0.5))]


def main():
    a = sys.argv[1:]
    if not a or a[0].startswith('-'):
        sys.exit(__doc__)
    D = a[0]
    nodes = {}
    for n in ('rover',) + RELAYS + ('laptop',):
        p = os.path.join(D, n)
        if os.path.isdir(p) and any(f.endswith('.pcap') for f in os.listdir(p)):
            nodes[n] = ra.load(p)
            print('%-6s %7d frames  %s' % (n, len(nodes[n][0]), nodes[n][1]['self']))
        else:
            print('%-6s no capture' % n)
    if not nodes:
        sys.exit('nothing to analyse')
    info = next(iter(nodes.values()))[1]
    ROVER, LAPTOP = info['rover'], info['laptop']
    relay_mac = {n: nodes[n][1]['self'] for n in RELAYS if n in nodes}
    mac_relay = {m: n for n, m in relay_mac.items()}
    t_lo = max(f[0][0]['t'] for f in nodes.values() if f[0])
    t_hi = min(f[0][-1]['t'] for f in nodes.values() if f[0])
    if '--from' in a:
        t_lo = max(t_lo, ra.day_time(t_lo, a[a.index('--from') + 1]))
    if '--to' in a:
        t_hi = min(t_hi, ra.day_time(t_lo, a[a.index('--to') + 1]))
    print('common time %s -> %s (%.0f s); frames sent in the last %.0f s are not judged' % (
        ra.hhmmss(t_lo), ra.hhmmss(t_hi), t_hi - t_lo, T_FRAME))

    # index of each capture: key -> times, for the frames that matter at that node
    def index(node, cond):
        ix = collections.defaultdict(list)
        if node in nodes:
            for r in nodes[node][0]:
                if 'key' in r and r.get('bt') not in (ra.T_OGM, ra.T_BCAST) and cond(r):
                    ix[r['key']].append(r['t'])
        return ix

    def take(ix, key, t0):
        """first time of `key` after t0 - 0.5 s (clock offset) within T_FRAME; removed so a repeat matches the next"""
        ts = ix.get(key)
        if not ts:
            return None
        for i, t in enumerate(ts):
            if t0 - 0.5 <= t <= t0 + T_FRAME:
                return ts.pop(i)
        return None

    report = []
    for src, dst, sname, dname in ((ROVER, LAPTOP, 'rover', 'laptop'), (LAPTOP, ROVER, 'laptop', 'rover')):
        if sname not in nodes:
            print('\n%s -> %s: no capture at the %s, skipped' % (sname, dname, sname))
            continue
        sent = [r for r in nodes[sname][0] if r['src'] == src and r.get('bdest') == dst
                and r.get('bt') not in (ra.T_OGM, ra.T_BCAST) and 'key' in r and t_lo <= r['t'] <= t_hi - T_FRAME]
        r_in, r_out, d_via = {}, {}, {}
        for n, m in relay_mac.items():
            r_in[n] = index(n, lambda r, m=m: r['src'] == src and r['dst'] == m)
            r_out[n] = index(n, lambda r, m=m: r['src'] == m and r['dst'] == dst)
        d_dir = index(dname, lambda r: r['dst'] == dst and r['src'] == src)
        rows = []
        for r in sent:
            k, t = r['key'], r['t']
            nh = r['dst']
            x = {'r': r, 't_sent': t, 'next': mac_relay.get(nh) or ('direct' if nh == dst else nh)}
            if nh not in d_via:      # frames reaching the destination from this next hop
                d_via[nh] = index(dname, lambda r, nh=nh: r['dst'] == dst and r['src'] == nh)
            if x['next'] == 'direct':
                x['t_dst'] = take(d_dir, k, t)
                x['fate'] = 'OK direct' if x['t_dst'] else 'LOST direct'
            else:
                n = mac_relay.get(nh)        # None: a next hop with no capture (relay not recorded)
                x['t_rin'] = take(r_in[n], k, t) if n else None
                x['t_rout'] = take(r_out[n], k, x['t_rin']) if x['t_rin'] else None
                x['t_dst'] = take(d_via[nh], k, x['t_rout']) if x['t_rout'] else None
                if not n:
                    x['t_dst'] = take(d_via[nh], k, t)
                    x['fate'] = 'OK' if x['t_dst'] else 'LOST (no relay capture)'
                elif not x['t_rin']:
                    x['fate'] = 'LOST hop 1'
                elif not x['t_rout']:
                    x['fate'] = 'DROPPED in relay'
                elif dname not in nodes:
                    x['fate'] = 'relayed (no %s capture)' % dname
                elif not x['t_dst']:
                    x['fate'] = 'LOST hop 2'
                else:
                    x['fate'] = 'OK'
            rows.append(x)
        report.append((sname, dname, rows))

        # clock-corrected hop delays: offset = min delay - 1 ms
        def hop(a_, b_):
            v = [x[b_] - x[a_] for x in rows if x.get(a_) and x.get(b_)]
            if not v:
                return []
            off = min(v) - 0.001
            return [(d - off) * 1000 for d in v]
        print('\n%s -> %s  (%d frames sent)' % (sname.upper(), dname.upper(), len(rows)))
        via = collections.Counter(x['next'] for x in rows)
        print('  next hop: ' + ', '.join('%s %d (%.0f%%)' % (v, c, 100.0 * c / len(rows)) for v, c in via.most_common()))
        fates = ['OK', 'OK direct', 'LOST hop 1', 'DROPPED in relay', 'LOST hop 2', 'LOST direct']
        print('  %-11s %7s ' % ('type', 'sent') + ' '.join('%10s' % f.replace('DROPPED in relay', 'DROP relay') for f in fates))
        by = collections.defaultdict(list)
        for x in rows:
            by[x['r']['c']].append(x)
        for c, xs in sorted(by.items(), key=lambda kv: -len(kv[1])):
            cnt = collections.Counter(x['fate'] for x in xs)
            print('  %-11s %7d ' % (c, len(xs)) + ' '.join(
                '%10s' % ('%d %3.0f%%' % (cnt[f], 100.0 * cnt[f] / len(xs)) if cnt[f] else '-') for f in fates))
        other = collections.Counter(x['fate'] for x in rows if x['fate'] not in fates)
        if other:
            print('  other: ' + ', '.join('%s %d' % kv for kv in other.items()))
        for n in relay_mac:          # per relay: its own clock offset, so its own hop delays
            all_rows, rows_n = rows, [x for x in rows if x['next'] == n]
            if not rows_n:
                continue
            rows = rows_n
            h1, h2 = hop('t_sent', 't_rin'), hop('t_rout', 't_dst')
            hr = [(x['t_rout'] - x['t_rin']) * 1000 for x in rows if x.get('t_rin') and x.get('t_rout')]  # relay clock only
            cnt = collections.Counter(x['fate'] for x in rows)
            print('  via %-5s %6d frames: OK %d, lost hop 1 %d, drop in relay %d, lost hop 2 %d' % (
                n, len(rows), cnt['OK'], cnt['LOST hop 1'], cnt['DROPPED in relay'], cnt['LOST hop 2']))
            print('    delay ms (median / p95):  hop 1 %.1f / %.1f   in relay %.2f / %.2f   hop 2 %.1f / %.1f' % (
                q(h1, .5), q(h1, .95), q(hr, .5), q(hr, .95), q(h2, .5), q(h2, .95)))
            rows = all_rows

        if sname == 'rover':
            # map messages: lost if any frame is lost; where the first lost frame died
            msgs = collections.OrderedDict()
            for x in rows:
                if x['r']['c'] == 'map' and 'ip' in x['r']:
                    msgs.setdefault(x['r']['ip'], []).append(x)
            ok = collections.Counter()
            for xs in msgs.values():
                bad = [x['fate'] for x in xs if not x['fate'].startswith('OK')]
                ok[bad[0] if bad else 'OK'] += 1
            n = len(msgs)
            if n:
                print('  MAP MESSAGES sent: %d  -> ' % n + '  '.join(
                    '%s %d (%.0f%%)' % (k, v, 100.0 * v / n) for k, v in ok.most_common()))
                print('  frames per map message: median %.0f' % statistics.median(len(v) for v in msgs.values()))
            with open(os.path.join(D, 'path_maps.csv'), 'w', newline='') as fh:
                w = csv.writer(fh)
                w.writerow(['time', 'datetime', 'ip_id', 'frames', 'ok', 'lost_hop1', 'dropped_relay', 'lost_hop2', 'result'])
                for k, xs in msgs.items():
                    c = collections.Counter(x['fate'] for x in xs)
                    bad = [x['fate'] for x in xs if not x['fate'].startswith('OK')]
                    w.writerow(['%.3f' % xs[0]['t_sent'], ra.hhmmss(xs[0]['t_sent']), k[2], len(xs),
                                c['OK'] + c['OK direct'], c['LOST hop 1'], c['DROPPED in relay'], c['LOST hop 2'],
                                bad[0] if bad else 'OK'])

    # per minute, rover -> laptop, maps and TF
    for sname, dname, rows in report:
        if sname != 'rover':
            continue
        print('\nPER MINUTE rover -> laptop:   map frames sent / lost hop1 / relay drop / lost hop2 | tf the same')
        mins = collections.OrderedDict()
        for x in rows:
            m = mins.setdefault(ra.hhmmss(x['t_sent'])[:5], collections.Counter())
            c = 'map' if x['r']['c'] == 'map' else 'tf' if x['r']['c'] == 'tf_data' else None
            if c:
                m[c] += 1
                m[c + x['fate']] += 1
        for k, m in mins.items():
            print('  %s  map %5d %5d %5d %5d | tf %5d %5d %5d %5d' % (k, m['map'], m['mapLOST hop 1'],
                  m['mapDROPPED in relay'], m['mapLOST hop 2'], m['tf'], m['tfLOST hop 1'], m['tfDROPPED in relay'],
                  m['tfLOST hop 2']))
        with open(os.path.join(D, 'path_frames.csv'), 'w', newline='') as fh:
            w = csv.writer(fh)
            w.writerow(['t_sent', 'datetime', 'type', 'bytes', 'ip_id', 'ip_offset', 'next_hop', 'fate',
                        't_relay_in', 't_relay_out', 't_laptop'])
            for x in rows:
                r = x['r']
                w.writerow(['%.6f' % x['t_sent'], ra.hhmmss(x['t_sent']), r['c'], r['len'],
                            r['ip'][2] if 'ip' in r else '', r.get('ip_off', ''), x['next'], x['fate']] +
                           ['%.6f' % x[k] if x.get(k) else '' for k in ('t_rin', 't_rout', 't_dst')])
    print('\nfiles: %s/path_frames.csv, path_maps.csv' % D)


if __name__ == '__main__':
    main()
