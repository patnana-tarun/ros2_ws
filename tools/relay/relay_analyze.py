#!/usr/bin/env python3
"""RELAY ANALYSIS (laptop): what the relay received, passed on and lost, per packet type, from a folder that
node_capture.sh recorded on the relay (cap_*.pcap + counters.csv + meta.txt).

How a frame is read: Wi-Fi/Ethernet header -> BATMAN header (unicast, or a BATMAN fragment when the frame
was too big for the Wi-Fi MTU) -> the packet inside: IPv4 -> UDP -> DDS (RTPS) messages.
Packet types:
  map         pieces of a map message (a UDP message > 3000 bytes, split into IP fragments, and its BATMAN
              fragments); DDS data of the map writer
  tf_data     small DDS data messages from the rover (TF ~30/s, plus the 1 Hz status messages)
  dds_ctrl    DDS messages without data: heartbeats, acknowledgements (the laptop acking maps)
  batman_ogm  BATMAN route messages;  arp / icmp (ping) / other
Received = a frame from a neighbour (rover or laptop); passed on = the same frame sent by the relay (matched
byte by byte, TTL ignored); NOT passed on = lost INSIDE the relay (queue drop). The time between the two is
the time the frame waited in the relay. Frames lost on the air BEFORE the relay never show up here: a map
message with missing pieces at the relay's input = lost on hop 1 (rover -> relay).
Usage: relay_analyze.py CAPTURE_DIR [--from HH:MM:SS] [--to HH:MM:SS]
Writes in CAPTURE_DIR: frames.csv (one row per frame), maps.csv (one row per map message), minutes.csv."""
import collections, csv, glob, math, os, re, statistics, struct, sys, time

ROVER_IP, LAPTOP_IP = '192.168.123.2', '192.168.123.1'
BAT = 0x4305
T_UNI, T_FRAG, T_4ADDR, T_ICMP, T_TVLV, T_BCAST, T_OGM = 0x40, 0x41, 0x42, 0x43, 0x44, 0x01, 0x00
BIG_UDP = 3000


def args():
    a = sys.argv[1:]
    if not a or a[0].startswith('-'):
        sys.exit(__doc__)
    o = {'dir': a[0], 'from': None, 'to': None}
    for k in ('--from', '--to'):
        if k in a:
            o[k[2:]] = a[a.index(k) + 1]
    return o


def read_meta(d):
    m = {}
    try:
        txt = open(os.path.join(d, 'meta.txt')).read()
    except OSError:
        return m
    for k in ('self_mac', 'rover_mac', 'laptop_mac'):
        r = re.search(k + r'=(\S+)', txt)
        if r:
            m[k] = r.group(1).lower()
    return m


def pcap(path):
    with open(path, 'rb') as f:
        gh = f.read(24)
        if len(gh) < 24:
            return
        magic = struct.unpack('<I', gh[:4])[0]
        e, div = {0xa1b2c3d4: ('<', 1e6), 0xd4c3b2a1: ('>', 1e6), 0xa1b23c4d: ('<', 1e9),
                  0x4d3cb2a1: ('>', 1e9)}.get(magic, (None, None))
        if e is None or struct.unpack(e + 'I', gh[20:24])[0] != 1:
            print('skip (not an Ethernet pcap):', path)
            return
        while True:
            h = f.read(16)
            if len(h) < 16:
                return
            s, frac, incl, orig = struct.unpack(e + 'IIII', h)
            d = f.read(incl)
            if len(d) < incl:          # file cut while tcpdump was writing it
                return
            yield s + frac / div, orig, d


def is_builtin(writer_hex):
    """DDS built-in (discovery) writer: entity kind byte 0xc2 / 0xc3 / 0xc7."""
    return int(writer_hex[-2:], 16) & 0xc0 == 0xc0


def mac(b):
    return ':'.join('%02x' % x for x in b)


def ip4(b):
    return '.'.join(str(x) for x in b)


def rtps(pl, r):
    """DDS submessages: ids, and (writer id, sequence number) of DATA / DATA_FRAG."""
    if pl[:4] != b'RTPS':
        return
    ids, data, p = [], [], 20
    while p + 4 <= len(pl):
        sid, fl = pl[p], pl[p + 1]
        e = '<' if fl & 1 else '>'
        n = struct.unpack(e + 'H', pl[p + 2:p + 4])[0]
        body = pl[p + 4:p + 4 + n] if n else pl[p + 4:]
        ids.append(sid)
        if sid in (0x15, 0x16) and len(body) >= 20:
            hi, lo = struct.unpack(e + 'iI', body[12:20])
            data.append((body[8:12].hex(), (hi << 32) | lo))
        if n == 0:
            break
        p += 4 + n
    r['rtps'] = ids
    r['data'] = data


def inner(b, r):
    """The Ethernet frame inside BATMAN: IPv4 / UDP / RTPS."""
    if len(b) < 14:
        return
    et = int.from_bytes(b[12:14], 'big')
    if et == 0x0806:
        r['cls'] = 'arp'
        return
    if et != 0x0800 or len(b) < 34:
        r['cls'] = 'other'
        return
    ip = b[14:]
    ihl = (ip[0] & 15) * 4
    ff = int.from_bytes(ip[6:8], 'big')
    r['ip'] = (ip4(ip[12:16]), ip4(ip[16:20]), int.from_bytes(ip[4:6], 'big'))
    r['ip_payload'] = int.from_bytes(ip[2:4], 'big') - ihl
    r['ip_off'] = (ff & 0x1fff) * 8
    r['ip_mf'] = bool(ff & 0x2000)
    proto = ip[9]
    if proto == 1:
        r['cls'] = 'icmp'
    elif proto == 6:
        r['cls'] = 'tcp'                 # e.g. ssh
    elif proto != 17:
        r['cls'] = 'ip_other'
    elif proto == 17 and r['ip_off'] == 0 and len(ip) >= ihl + 8:
        u = ip[ihl:]
        r['udp_len'] = int.from_bytes(u[4:6], 'big')
        rtps(u[8:], r)


def decode(d, orig_len):
    r = {'src': mac(d[6:12]), 'dst': mac(d[0:6]), 'len': orig_len}
    if int.from_bytes(d[12:14], 'big') != BAT or len(d) < 16:
        r['cls'] = 'not_batman'
        return r
    b = d[14:]
    t = r['bt'] = b[0]
    if t == T_OGM:
        r['cls'] = 'batman_ogm'
    elif t == T_UNI:
        r['bdest'] = mac(b[4:10])        # BATMAN final destination (not the next hop)
        inner(b[10:], r)
    elif t == T_4ADDR:
        r['bdest'] = mac(b[4:10])
        inner(b[18:], r)
    elif t == T_BCAST:
        r['cls'] = 'broadcast'
    elif t == T_FRAG and len(b) >= 20:
        r['frag'] = (mac(b[10:16]), int.from_bytes(b[16:18], 'big'))       # (origin, BATMAN frag seqno)
        r['bdest'] = mac(b[4:10])
        r['frag_size'] = int.from_bytes(b[18:20], 'big')                    # whole packet, all pieces
        r['frag_part'] = orig_len - 14 - 20                                  # this piece
        r['frag_no'] = b[3] >> 4
        # BATMAN cuts from the END: piece 0 = the last bytes, the highest number = the first bytes (headers).
        # Keep the start of each piece; the headers are rebuilt per group in main().
        r['frag_payload'] = bytes(b[20:180])
    elif t in (T_ICMP, T_TVLV):
        r['cls'] = 'batman_ctrl'
    else:
        r['cls'] = 'batman_other'
    # BATMAN frame without TTL (+ TTVN for unicast): the same bytes before and after the relay
    k = bytearray(b)
    k[2] = 0
    if t in (T_UNI, T_4ADDR):
        k[3] = 0
    r['key'] = bytes(k)
    return r


def pct(a, b):
    return 100.0 * a / b if b else float('nan')


def q(v, p):
    if not v:
        return float('nan')
    v = sorted(v)
    return v[min(len(v) - 1, int(p * (len(v) - 1) + 0.5))]


def hhmmss(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


def day_time(t0, hms):
    """HH:MM:SS on the day of time t0 -> epoch seconds."""
    lt = time.localtime(t0)
    h, m, sec = (int(x) for x in hms.split(':'))
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, sec, 0, 0, -1))


def load(D, t_from=-math.inf, t_to=math.inf):
    """Every frame of a node's capture folder, decoded and classified (map / tf_data / dds_ctrl / ...).
    Returns (frames sorted by time, info dict: self, rover, laptop MACs, map_writers)."""
    meta = read_meta(D)
    files = sorted(glob.glob(os.path.join(D, '*.pcap')))
    if not files:
        sys.exit('no .pcap files in ' + D)
    frames = []
    for f in files:
        for t, ol, d in pcap(f):
            if t_from <= t <= t_to:
                r = decode(d, ol)
                r['t'] = t
                frames.append(r)
    frames.sort(key=lambda r: r['t'])
    SELF = meta.get('self_mac') or (collections.Counter(r['src'] for r in frames).most_common(1)[0][0] if frames else '')
    ROVER, LAPTOP = meta.get('rover_mac', '2c:cf:67:34:1d:9c'), meta.get('laptop_mac', '28:a4:4a:ac:3c:1c')

    # ---- 1. BATMAN fragment groups: the head piece tells what the whole group is
    groups = collections.defaultdict(list)
    for r in frames:
        if 'frag' in r:
            groups[(r['frag'], r['src'])].append(r)
    for g in groups.values():
        g.sort(key=lambda r: -r['frag_no'])
        head = g[0]                                   # highest piece number = the start of the packet
        buf = head['frag_payload']
        if len(g) > 1 and g[1]['frag_no'] == head['frag_no'] - 1 and head['frag_part'] <= len(buf):
            buf = buf[:head['frag_part']] + g[1]['frag_payload']      # + start of the next piece (UDP, DDS)
        if len(buf) > 24 and buf[0] in (T_UNI, T_4ADDR) and buf[1] == 15:
            inner(buf[10 if buf[0] == T_UNI else 18:], head)
        for r in g:
            r.pop('frag_payload', None)
            if r is not head and 'ip' in head:
                for k in ('ip', 'ip_payload', 'ip_off', 'ip_mf', 'udp_len', 'rtps', 'data', 'cls'):
                    if k in head:
                        r[k] = head[k]
                r['frag_tail'] = True

    # ---- 2. IP message (datagram) -> map or not. The map writer = the DDS writer of the big messages.
    big_writers = collections.Counter()
    dgram = {}                                    # ip key -> udp_len / writer / sn (from its first fragment)
    for r in frames:
        if 'ip' in r and 'udp_len' in r and not r.get('frag_tail'):
            dgram.setdefault(r['ip'], {}).update(udp_len=r['udp_len'], data=r.get('data', []), rtps='rtps' in r)
            if r['udp_len'] > BIG_UDP:
                for w, _ in r.get('data', []):
                    big_writers[w] += 1
    # user writers only: the last byte of a DDS entity id is its kind, 0xc2/0xc3/0xc7 = built-in (discovery)
    map_writers = {w for w, n in big_writers.items() if n >= 2 and not is_builtin(w)}

    def cls_of(r):
        if 'cls' in r and r['cls'] not in ('other',):
            return r['cls']
        if 'ip' not in r:
            return 'frag_unknown' if 'frag' in r else r.get('cls', 'other')
        dg = dgram.get(r['ip'], {})
        data = dg.get('data') or r.get('data') or []
        if any(w in map_writers for w, _ in data):
            return 'map'
        if data and all(is_builtin(w) for w, _ in data):
            return 'dds_discovery'
        if not dg and (r.get('ip_mf') or r.get('ip_off')):
            return 'ip_frag_unknown'                 # a piece whose first piece (with the headers) is missing here
        if data:
            return 'tf_data' if r['ip'][0] == ROVER_IP else 'data_other'
        if 'rtps' in r or dg.get('rtps'):
            return 'dds_ctrl'
        return r.get('cls', 'udp_other')
    for r in frames:
        r['c'] = cls_of(r)
    return frames, dict(self=SELF, rover=ROVER, laptop=LAPTOP, map_writers=map_writers, dgram=dgram)


def main():
    o = args()
    D = o['dir']
    frames, info = load(D)
    if not frames:
        sys.exit('no frames')
    t_from = day_time(frames[0]['t'], o['from']) if o['from'] else -math.inf
    t_to = day_time(frames[0]['t'], o['to']) if o['to'] else math.inf
    frames = [r for r in frames if t_from <= r['t'] <= t_to]
    if not frames:
        sys.exit('no frames in the chosen time range')
    SELF, ROVER, LAPTOP = info['self'], info['rover'], info['laptop']
    map_writers, dgram = info['map_writers'], info['dgram']
    name = {ROVER: 'rover', LAPTOP: 'laptop', SELF: 'relay'}

    # ---- 3. match: received from a neighbour -> sent on by the relay
    end_t = frames[-1]['t']
    pending = collections.defaultdict(collections.deque)
    for r in frames:
        if 'key' not in r or r.get('bt') in (T_OGM, T_BCAST):
            continue
        if r['src'] != SELF:
            r['dir'] = 'in'
            pending[r['key']].append(r)
        else:
            r['dir'] = 'out'
            dq = pending.get(r['key'])
            if dq:
                src = dq.popleft()
                src['fwd_delay'] = r['t'] - src['t']
                r['fwd_of'] = True
    for r in frames:
        # the relay must pass a frame on when it was sent to the relay but BATMAN's final destination is another node
        r['transit'] = r.get('dir') == 'in' and r['dst'] == SELF and r.get('bdest') not in (None, SELF)
        if r['transit'] and 'fwd_delay' not in r:
            r['lost_in_relay'] = r['t'] < end_t - 2.0      # not passed on (the last 2 s: capture ended)

    # ---- 4. summary per type, rover -> laptop direction (the map direction) and back
    print('RELAY CAPTURE %s  %s -> %s  (%d frames, relay %s)' % (os.path.basename(os.path.normpath(D)),
          hhmmss(frames[0]['t']), hhmmss(end_t), len(frames), SELF))
    for src, dst in ((ROVER, LAPTOP), (LAPTOP, ROVER)):
        rows = [r for r in frames if r['transit'] and r['src'] == src and r.get('bdest') == dst]
        if not rows:
            print('\n%s -> relay -> %s: no frames passed through the relay' % (name[src], name[dst]))
            continue
        print('\n%s -> relay -> %s (frames the relay had to pass on):' % (name[src].upper(), name[dst].upper()))
        print('  %-12s %8s %8s %8s %7s | wait in relay ms: %6s %6s %6s' % (
            'type', 'received', 'sent on', 'LOST', 'lost%', 'median', 'p95', 'max'))
        by = collections.defaultdict(list)
        for r in rows:
            by[r['c']].append(r)
        for c, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
            fw = [r['fwd_delay'] * 1000 for r in rs if 'fwd_delay' in r]
            lost = sum(1 for r in rs if r.get('lost_in_relay'))
            print('  %-12s %8d %8d %8d %6.1f%% | %24.1f %6.1f %6.1f' % (
                c, len(rs), len(fw), lost, pct(lost, len(rs)), q(fw, 0.5), q(fw, 0.95), max(fw) if fw else float('nan')))
    bfr = sum(1 for r in frames if 'frag' in r)
    print('\nBATMAN fragments: %d of %d frames (%.0f %%): a frame was too big for the Wi-Fi MTU and was cut in two'
          % (bfr, len(frames), pct(bfr, len(frames))))

    # ---- 5. map messages: complete at the relay's input (hop 1 ok) / complete at its output (left the relay)
    maps = collections.OrderedDict()
    for r in frames:
        if r['c'] != 'map' or 'ip' not in r or r['ip'][0] != ROVER_IP or r.get('dir') not in ('in', 'out'):
            continue
        m = maps.setdefault(r['ip'], {'t': r['t'], 'in': {}, 'out': {}, 'udp_len': None, 'sn': None})
        # one entry per IP fragment (its offset): [IP payload bytes, BATMAN pieces {seqno: bytes}, BATMAN size]
        u = m[r['dir']].setdefault(r['ip_off'], [r.get('ip_payload', 0), collections.Counter(), None])
        if 'frag' in r:
            u[1][r['key'][:20]] = r['frag_part']          # BATMAN header: seqno + piece number
            u[2] = r['frag_size']
        else:
            u[2] = 0                                        # whole IP fragment in one frame
        dg = dgram.get(r['ip'], {})
        m['udp_len'] = m['udp_len'] or dg.get('udp_len')
        for w, sn in dg.get('data', []):
            if w in map_writers:
                m['sn'] = sn

    def complete(m, side):
        """Every IP fragment there (BATMAN pieces add up to their size) and they add up to the UDP message."""
        if not m['udp_len']:
            return False
        ok = [u for u in m[side].values() if u[2] == 0 or (u[2] and sum(u[1].values()) >= u[2])]
        return len(ok) == len(m[side]) and sum(u[0] for u in ok) >= m['udp_len']
    nmap = len(maps)
    cin = sum(1 for m in maps.values() if complete(m, 'in'))
    cout = sum(1 for m in maps.values() if complete(m, 'out'))
    sns = collections.defaultdict(list)
    for m in maps.values():
        if m['sn'] is not None:
            sns[m['sn']].append(m)
    print('\nMAP MESSAGES rover -> laptop seen at the relay: %d (DDS map samples: %d, sends incl. repeats: %.1f each)'
          % (nmap, len(sns), (sum(len(v) for v in sns.values()) / len(sns)) if sns else float('nan')))
    print('  complete at the relay INPUT  (all pieces arrived over hop 1): %d (%.0f %%)  -> missing = lost on hop 1'
          % (cin, pct(cin, nmap)))
    print('  complete at the relay OUTPUT (all pieces sent on to hop 2):   %d (%.0f %%)  -> in but not out = lost IN the relay'
          % (cout, pct(cout, nmap)))
    if sns:
        ok = sum(1 for v in sns.values() if any(complete(m, 'out') for m in v))
        print('  map samples that left the relay complete at least once: %d of %d (%.0f %%)' % (ok, len(sns), pct(ok, len(sns))))
    print('  (lost on hop 2 relay -> laptop cannot be seen here: compare with the laptop receiver log)')

    # ---- 6. counters per minute (queue drops, BATMAN, TQ)
    cnt = []
    try:
        cnt = [r for r in csv.DictReader(open(os.path.join(D, 'counters.csv'))) if t_from <= float(r['time']) <= t_to]
    except OSError:
        pass
    mins = collections.OrderedDict()
    for r in frames:
        k = hhmmss(r['t'])[:5]
        m = mins.setdefault(k, collections.Counter())
        if r['transit'] and r['src'] == ROVER:
            m['map_in' if r['c'] == 'map' else 'tf_in' if r['c'] == 'tf_data' else 'oth_in'] += 1
            if r.get('lost_in_relay'):
                m['map_lost' if r['c'] == 'map' else 'tf_lost' if r['c'] == 'tf_data' else 'oth_lost'] += 1
        if 'frag' in r:
            m['bfrag'] += 1
    by_min = collections.defaultdict(list)
    for r in cnt:
        by_min[r['datetime'][:5]].append(r)

    def delta(rs, c):
        """Increase of a counter over the minute; a counter that went down was reset (queue replaced)."""
        v = [int(x[c]) for x in rs if x.get(c, '') not in ('', None)]
        return sum(b - a if b >= a else b for a, b in zip(v, v[1:])) if len(v) >= 2 else ''

    def avg(rs, c):
        v = [float(x[c]) for x in rs if x.get(c, '') not in ('', None)]
        return '%.0f' % statistics.mean(v) if v else ''
    head = ['minute', 'map_in', 'map_lost_in_relay', 'tf_in', 'tf_lost_in_relay', 'other_in', 'batman_frags',
            'queue_drops', 'queue_backlog_max', 'wlan_tx_dropped', 'tq_rover', 'tq_laptop']
    out_rows = []
    for k, m in mins.items():
        rs = by_min.get(k, [])
        bl = [int(x['qdisc_backlog_pkt']) for x in rs if x.get('qdisc_backlog_pkt')]
        out_rows.append([k, m['map_in'], m['map_lost'], m['tf_in'], m['tf_lost'], m['oth_in'], m['bfrag'],
                         delta(rs, 'qdisc_dropped'), max(bl) if bl else '', delta(rs, 'wlan_tx_dropped'),
                         avg(rs, 'tq_rover'), avg(rs, 'tq_laptop')])
    print('\nPER MINUTE (from the rover; queue drops = frames the relay\'s send queue threw away):')
    print('  ' + ' '.join('%-9s' % h[:9] for h in head))
    for row in out_rows:
        print('  ' + ' '.join('%-9s' % v for v in row))

    # ---- 7. files
    with open(os.path.join(D, 'minutes.csv'), 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerows(out_rows)
    with open(os.path.join(D, 'maps.csv'), 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['time', 'datetime', 'ip_id', 'dds_sn', 'udp_len', 'ip_frags_in', 'ip_frags_out', 'complete_in', 'complete_out'])
        for k, m in maps.items():
            w.writerow(['%.3f' % m['t'], hhmmss(m['t']), k[2], m['sn'] if m['sn'] is not None else '', m['udp_len'] or '',
                        len(m['in']), len(m['out']), int(complete(m, 'in')), int(complete(m, 'out'))])
    with open(os.path.join(D, 'frames.csv'), 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['time', 'datetime', 'direction', 'from', 'to', 'type', 'bytes', 'batman_frag', 'ip_id', 'ip_offset',
                    'passed_on', 'wait_ms', 'lost_in_relay'])
        for r in frames:
            w.writerow(['%.6f' % r['t'], hhmmss(r['t']), r.get('dir', ''), name.get(r['src'], r['src']),
                        name.get(r['dst'], r['dst']), r['c'], r['len'], int('frag' in r),
                        r['ip'][2] if 'ip' in r else '', r.get('ip_off', ''),
                        int('fwd_delay' in r) if r['transit'] else '',
                        '%.2f' % (r['fwd_delay'] * 1000) if 'fwd_delay' in r else '',
                        int(bool(r.get('lost_in_relay'))) if r['transit'] else ''])
    print('\nfiles: %s/{frames,maps,minutes}.csv' % D)


if __name__ == '__main__':
    main()
