#!/usr/bin/env python3
"""LIVE VIEW for the Pi Zero 2W scenario (2026-12-25, short terminal line 2026-12-26). One line per second with
only what is needed to decide (comm_quality_zero.py):
  Q-NEW4   on-time TF PDR, longest TF silence, TF latency p95, the laptop's own batctl o TQ -> score + level
           (OK / WATCH / WARNING / DEPLOY): the link the rover is on now
  NODE     the relay cycle (2026-12-27): DIRECT (rover <-> laptop) -> COME-BACK (Q-NEW4 WARNING/DEPLOY: come back
           2-3 m, drop a node) -> JOINING (new node in the table: wait) -> READY (TQ to it >= 240 and Q-NEW4 OK for
           10 s: move on) -> RELAY (route to the rover through the node); then again for the next node
  hop      hops to the rover from the laptop's own batctl o (next hop = the rover -> 1, else 2)
  TQrov    laptop batctl o TQ to the rover;  TQzro: to the Pi Zero (- = not in the table)
  mapPub   YES = the rover's map heartbeat count went up in the last 10 s (the rover is publishing maps);
           no = heartbeats arrive but no new map (SLAM stopped); ? = no heartbeat for 5 s (link, cannot tell)
  mapGap   seconds between the last two maps (just after a map), else seconds since the last map, counting up
  Z4, B4   the levels of the older Q-ZERO4 / Q-BEST4, kept as a backup (only their DEPLOY start / end printed)
The weight variants (CRITIC, Entropy, MEREC, AHP), QUALITY v2 and the comm_score table are NOT shown here: they
are all in the merged CSV and _score.txt (merge_zero.py). Printing only: nothing is sent to the rover.
mesh_live.py and comm_quality.py are not changed.
Usage: mesh_live_zero.py BLACKBOX_LOG [PI_DISTANCE_CSV] [STATE_FILE] [--log-time] [--tq=TQ_SOURCE] [--state-out=F]
  --log-time: take the time from the log's REPORT lines and not the clock, and no local batctl (to check the
              output on a replayed log); --tq=: TQ for that replay (a tq_STAMP.csv or a mesh_capture folder).
  --state-out=F: write the NODE state, Q-NEW4 level / score, TQ to the rover and hops to F each second (one JSON
              line, for node_state_pub.py -> /mesh/node_state -> the rover's node_state_listener.py; 2026-12-27).
  Ends with Ctrl+C, or when STATE_FILE disappears."""
import datetime, json, math, os, re, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_quality_zero as cz
from comm_quality import HB as cq_hb

ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
LOG_TIME = '--log-time' in sys.argv
TQ_SRC = next((a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--tq=')), None)
STATE_OUT = next((a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--state-out=')), None)
BB = ARGS[0]
PI_CSV = ARGS[1] if len(ARGS) > 1 else ''
STATE = ARGS[2] if len(ARGS) > 2 else ''
PI = 'fyp@192.168.123.2'
dist = {'row': None, 'cols': None}
child = {'p': None}            # the ssh tail process, stopped when the live view ends
TQ_REPLAY = cz.read_tq(TQ_SRC) if TQ_SRC else []


def follow_distance():
    """Newest distance row from the Pi (tail -F survives the file appearing a moment later)."""
    try:
        p = subprocess.Popen(['ssh', '-o', 'ConnectTimeout=8', PI, 'tail -n 2 -F ' + PI_CSV],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)
        child['p'] = p
    except OSError:
        return
    for line in p.stdout:
        f = line.strip().split(',')
        if f and f[0] == 'timestamp':
            dist['cols'] = f
        elif dist['cols'] and len(f) == len(dist['cols']):
            dist['row'] = dict(zip(dist['cols'], f))


def local_tq():
    """comm_quality_zero.parse_batctl_o of this laptop's own batctl o (rover / Pi Zero TQ, next hop to the rover,
    hop 1/2, every relay node with its TQ); None = no reading."""
    try:
        p = subprocess.run(['sudo', '-n', 'batctl', 'o'], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return cz.parse_batctl_o(p.stdout) if p.returncode == 0 else None


COLOR = {'OK': '\033[32m', 'WATCH': '\033[33m', 'WARNING': '\033[1;31m', 'DEPLOY': '\033[1;37;41m',
         'ROVER': '\033[35m', 'OFF': '\033[36m', 'DIRECT': '\033[32m', 'COME-BACK': '\033[1;37;41m',
         'JOINING': '\033[1;33m', 'READY': '\033[1;32m', 'RELAY': '\033[36m'}
RESET = '\033[0m'
GRACE = 8                                   # first rows: the stream is still starting, no warning messages
clock = {'t': None}


def hms():
    return time.strftime('%H:%M:%S', time.localtime(clock['t'] if LOG_TIME and clock['t'] else time.time()))


def note(msg):
    print('%s  %s' % (hms(), msg), flush=True)


def num(v, fmt):
    return fmt % v if isinstance(v, (int, float)) else '-'


def write_state(node, level, v2, hop):
    """One JSON line for node_state_pub.py (write + rename: the reader never sees half a line)."""
    if not STATE_OUT:
        return
    q, tq = v2.get('q_new4'), v2.get('tq_o_rover') if v2.get('tq_o_known') else None
    d = {'node': node, 'level': level, 'hop': hop,
         'q': round(q, 3) if isinstance(q, float) and not math.isnan(q) else None,
         'tq': tq if isinstance(tq, (int, float)) and not (isinstance(tq, float) and math.isnan(tq)) else None}
    try:
        with open(STATE_OUT + '.tmp', 'w') as o:
            o.write(json.dumps(d))
        os.replace(STATE_OUT + '.tmp', STATE_OUT)
    except OSError:
        pass


def lvl(level, w=7):
    return '%s%-*s%s' % (COLOR.get(level, ''), w, level, RESET)


HDR = ('%-8s %3s %5s %5s | %5s %5s %5s | %6s %6s || %-4s %-7s | %-9s || %-7s %-7s | %6s %5s'
       % ('time', 'hop', 'TQrov', 'TQzro', 'TF%', 'TFgap', 'TFp95', 'mapPub', 'mapGap', 'QN4', 'NEW4', 'NODE',
          'Z4(bk)', 'B4(bk)', 'slam_d', 'v'))
if PI_CSV:
    threading.Thread(target=follow_distance, daemon=True).start()
while not os.path.exists(BB):
    time.sleep(0.5)
f = open(BB, errors='replace')
size = os.path.getsize(BB)
f.seek(max(0, size - 3_000_000))            # some history (last map arrivals and TF); printing starts now
if size > 3_000_000:
    f.readline()


def fresh():
    q = cz.QualityZero()
    q.tqo = list(TQ_REPLAY)
    return q


qv = fresh()
wz, wb, wn, wd = cz.zero4_state(), cz.best4_state(), cz.N4State(), cz.NodeState()
for line in f:                              # catch up without printing
    if 'BLACK BOX LOG OPENED' in line:      # this receiver's own start: older maps/TF do not count
        qv = fresh()
    qv.feed(line)
level_prev = {'Q-NEW4': 'OK', 'Q-ZERO4': 'OK', 'Q-BEST4': 'OK'}
n = 0
maps = []                                   # receive times of the last two maps
pub = {'seq': None, 'up_t': None, 'hb_t': None}   # rover's map heartbeat: last seq, when it went up, last seen
tn = cz.THRESH_N4
print('LIVE (Pi Zero 2W scenario), 1 line per second. hop / TQrov / TQzro = laptop batctl o: hops and TQ to the rover'
      ' / TQ to the Pi Zero. TF% on-time TF PDR (6 s), TFgap longest TF silence (ms), TFp95 TF latency p95 (ms), '
      'mapPub = rover publishing maps (YES / no / ? = no news), mapGap = s between maps (counts up while none).',
      flush=True)
print('Q-NEW4 (weights %s): WATCH Q<%.2f | WARNING Q<%.2f or no map %.0f s | DEPLOY = WARNING in %d %% of the last '
      '%d s | out after %d s with Q>=%.2f'
      % ('/'.join('%s %.2f' % kv for kv in cz.WEIGHTS_N4['final'].items()), tn['q_watch'], tn['q_warn'],
         tn['map_age_s'], cz.N4_SHARE * 100, cz.N4_WINDOW_S, cz.N4_CLEAR_S, tn['q_clear']), flush=True)
print('NODE: DIRECT -> COME-BACK (Q-NEW4 WARNING/DEPLOY: come back 2-3 m, drop a node) -> JOINING (wait) -> READY '
      '(TQ to the node >= %d and Q-NEW4 OK for %d s: move on) -> RELAY.  Z4 / B4 = old Q-ZERO4 / Q-BEST4 levels, '
      'backup only.' % (cz.NODE_TQ, cz.NODE_SETTLE_S), flush=True)


def announce(tag, st, level, raised, cleared, text, full):
    """full: print each condition start/end (Q-NEW4); else only the DEPLOY start / end (backup scores)."""
    if n < GRACE:
        raised, cleared = [], []
    elif n == GRACE:
        raised = sorted(set(raised) | st.active)
    pre = '[%s] ' % tag
    if full:
        for name in raised:
            col = ('DEPLOY' if name == 'DEPLOY'
                   else 'WARNING' if st.is_warn_cond(name) else 'ROVER' if name in ('ROVER', 'OFF') else 'WATCH')
            note('%s%s>>> %s started: %s%s' % (COLOR[col], pre, name, text.get(name, name), RESET))
        for name in cleared:
            note('%s<<< %s ended' % (pre, name))
    if n >= GRACE and level != level_prev[tag] and not full and 'DEPLOY' not in (level, level_prev[tag]):
        level_prev[tag] = level              # backup scores: only their DEPLOY start / end is printed
    if n >= GRACE and level != level_prev[tag]:
        note('%s%s=== LEVEL %s -> %s%s' % (COLOR.get(level, ''), pre, level_prev[tag], level, RESET))
        level_prev[tag] = level


try:
    while True:
        line = f.readline()
        if not line:
            if STATE and not os.path.exists(STATE):
                print('recording stopped (state file gone)')
                break
            time.sleep(0.2)
            continue
        if 'BLACK BOX LOG OPENED' in line:
            qv = fresh()
        qv.feed(line)
        mh = cq_hb.search(line)
        if mh and mh.group(2) == 'map':
            ht, sq = datetime.datetime.fromisoformat(mh.group(1)).timestamp(), int(mh.group(4))
            if pub['seq'] is None or sq != pub['seq']:
                pub['up_t'] = ht if pub['seq'] is not None else pub['up_t']
                pub['seq'] = sq
            pub['hb_t'] = ht
            continue
        if '[MESH_RX] map ' in line:
            m = re.search(r'recv_time=([\d.]+)', line)
            if m:
                maps = (maps + [float(m.group(1))])[-2:]
                pub['up_t'] = float(m.group(1))
            continue
        if '[REPORT] ' not in line:
            continue
        try:
            r = json.loads(line.split('[REPORT] ', 1)[1])
        except ValueError:
            continue
        if LOG_TIME:
            now = clock['t'] = datetime.datetime.fromisoformat(line[1:line.index(']')]).timestamp()
        else:
            now = time.time()
            tq = local_tq()                  # local table, every second
            if tq is not None:
                qv.add_tq(now, tq['rover'], tq['zero'], tq['via'], tq['nodes'])
                qv.tq, qv.tq_t, qv.tq_seen, qv.tq_from_report = tq['rover'], now, True, False   # old scores
        v2 = qv.row(now)
        ln = wn.update(v2)
        ld = wd.update(v2, ln[0])
        if ld[1] and n >= 1:                 # NODE: every change, with what to do
            note('%s[NODE] === %s: %s%s' % (COLOR.get(ld[0], ''), ld[0], cz.node_text(wd), RESET))
        lz = wz.update(v2)
        lb = wb.update(v2)
        announce('Q-NEW4', wn, *ln, cz.TEXT_N4, True)
        announce('Q-ZERO4', wz, *lz, cz.TEXT_Z4, False)
        announce('Q-BEST4', wb, *lb, cz.TEXT_B4, False)
        if n % 20 == 0:
            print(HDR, flush=True)
        n += 1
        d = dist['row'] or {}
        if maps and now - maps[-1] < 1.0 and len(maps) == 2:
            g = maps[1] - maps[0]            # a map just arrived: the gap it closed
        else:
            g = now - maps[-1] if maps else math.nan
        via = v2.get('tq_o_via')
        hop = (1 if via == 'direct' else 2) if via else r.get('hop_count')
        write_state(ld[0], ln[0], v2, hop)
        if pub['up_t'] is not None and now - pub['up_t'] <= 10:
            mp = 'YES'
        elif pub['hb_t'] is not None and now - pub['hb_t'] <= 5:
            mp = 'no'
        else:
            mp = '?'
        print('%-8s %3s %5s %5s | %5s %5s %5s | %6s %6s || %4s %s | %s || %s %s | %6s %5s' % (
            hms(), hop if hop is not None else '-',
            num(v2['tq_o_rover'], '%d') if v2['tq_o_known'] else '?',
            num(v2['tq_o_zero'], '%d') if v2['tq_o_known'] else '?',
            num(v2['tf_pdr_ot'], '%.0f'), num(v2['tf_gap_ms'], '%.0f'), num(v2['tf_lat_p95_ms'], '%.0f'),
            mp, '-' if math.isnan(g) else '%.1f' % g,
            num(v2['q_new4'], '%.2f'), lvl(ln[0]), lvl(ld[0], 9), lvl(lz[0]), lvl(lb[0]),
            d.get('slam_dist_m') or '-', d.get('speed_mps', '-')), flush=True)
except KeyboardInterrupt:
    print()
finally:
    if child['p'] is not None:              # never leave the ssh to the Pi running
        child['p'].terminate()
