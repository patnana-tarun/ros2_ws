#!/usr/bin/env python3
"""LIVE VIEW of a mesh recording (laptop terminal), one line per second, while the CSVs are written:
the receiver's per-second report (6 s rolling window, same values as its CSV row, read from its black-box log, no ROS) and the
newest row of the Pi's distance logger (ssh 'tail -F' of its CSV: ~100 bytes/s over the mesh).
QUALITY v2 columns (comm_quality.py, same code as merge_distance.py): the warning LEVEL (OK / WATCH / WARNING /
DEPLOY, or ROVER / OFF when the silence is not the link), Q2 = FINAL weights over map gap, map latency, ON-TIME
TF PDR (late = lost) and TF latency p95; a message is printed when a warning starts or ends. Printing only:
nothing is sent to the rover.
Usage: mesh_live.py BLACKBOX_LOG [PI_DISTANCE_CSV] [STATE_FILE]
Ends with Ctrl+C, or by itself when STATE_FILE disappears (mesh_collect.sh stop in another terminal)."""
import json, math, os, re, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_score as cs
import comm_quality as cq

BB = sys.argv[1]
PI_CSV = sys.argv[2] if len(sys.argv) > 2 else ''
STATE = sys.argv[3] if len(sys.argv) > 3 else ''
PI = 'fyp@192.168.123.2'
EXPLORER_MAC = '2c:cf:67:34:1d:9c'
dist = {'row': None, 'cols': None}
child = {'p': None}            # the ssh tail process, killed when the live view ends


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
    """TQ of the explorer from this laptop's own BATMAN table (no traffic over the mesh); None = no route."""
    try:
        p = subprocess.run(['sudo', '-n', 'batctl', 'o'], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    if p.returncode != 0 or 'Originator' not in p.stdout:
        return 'unknown'                     # cannot read the table: leave TQ to the receiver's REPORT
    for ln in p.stdout.splitlines():
        f = ln.replace('*', ' ').replace('(', ' ').replace(')', ' ').split()
        if len(f) >= 4 and f[0] == EXPLORER_MAC and f[2].isdigit():
            return int(f[2])
    return None


COLOR = {'OK': '\033[32m', 'WATCH': '\033[33m', 'WARNING': '\033[1;31m', 'DEPLOY': '\033[1;37;41m',
         'ROVER': '\033[35m', 'OFF': '\033[36m'}
RESET = '\033[0m'
GRACE = 8                                   # first rows: the stream is still starting, no warning messages


def note(msg):
    print('%s  %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


def num(v, fmt):
    return fmt % v if isinstance(v, (int, float)) else '-'


# Q = communication quality of this second (comm_score.py; 1 = best) with every weight set of the table:
# Qfin (FINAL 0.25 TF lat / 0.15 TF PDR / 0.20 map lat / 0.40 map gap), Qsub, Qahp, Qmer, Qcri, Qent;
# k = maps missed in a row in the current gap. The CSVs keep all six too (q_* columns, comm_scores.csv).
# PDR, latency and kB/s are the receiver's ROLLING-WINDOW values: last 6 s (rolling_span_sec), new value every
# 1 s; 'win' = window length (shorter only in the first 6 s of a recording). 'map' = a /map arrived in the
# last 1 s (map_active), 'gap' = the gap the second is in (as merge_distance.py): in a second with a new map the
# completed gap (that arrival minus the one before), else the time since the last map, counting up. hop/TQ = latest batctl poll (every 2 s).
QN = list(cs.WEIGHTS)                       # final, subjective, ahp, merec, critic, entropy
QH = ' '.join('%5s' % {'final': 'Qfin', 'subjective': 'Qsub'}.get(n, 'Q' + n[:3]) for n in QN)
HDR = ('%-8s %-7s %4s %5s %6s | %4s %6s %8s %8s %7s %3s %6s %3s %3s | %s %2s | %7s %7s %7s %6s'
       % ('time', 'level', 'Q2', 'TFp95', 'TFot%', 'win', 'PDR%', 'lat_avg', 'lat_max', 'kB/s', 'map', 'gap_s',
          'hop', 'TQ', QH, 'k', 'odom_d', 'slam_d', 'path', 'v'))
if PI_CSV:
    threading.Thread(target=follow_distance, daemon=True).start()
while not os.path.exists(BB):
    time.sleep(0.5)
f = open(BB, errors='replace')
size = os.path.getsize(BB)
f.seek(max(0, size - 3_000_000))            # some history for v2 (last map arrivals and TF); printing starts now
if size > 3_000_000:
    f.readline()
qv, ws = cq.Quality(), cq.WarningState()
for line in f:                              # catch up without printing
    if 'BLACK BOX LOG OPENED' in line:      # this receiver's own start: older maps/TF do not count
        qv = cq.Quality()
    qv.feed(line)
level_prev = 'OK'
n = 0
maps = []                                   # receive times of map arrivals (receiver's MESH_RX map lines)
last_ml = math.nan                          # last known map latency (a window without a map keeps it)
print('LIVE: 1 line per second, rolling 6 s window (Ctrl+C = stop + save).  distances in m, latency in ms', flush=True)
print('QUALITY v2: level WATCH Q2<%.2f or TQ<%d (%d s) | WARNING Q2<%.2f or no map %.0f s or 2+ of: TF p95>%d ms, '
      'on-time TF PDR<%d %%, map lat>%d ms (%d s) | DEPLOY = WARNING %d s in a row (printed only) | clear after %d s'
      ' | Q2 = %s weights'
      % (cq.THRESH['q_watch'], cq.THRESH['tq_watch'], cq.PERSIST_WATCH_S, cq.THRESH['q_warn'], cq.THRESH['map_age_s'],
         cq.THRESH['tf_lat_p95_ms'], cq.THRESH['tf_pdr_ot'], cq.THRESH['map_lat_ms'], cq.PERSIST_S,
         cq.DEPLOY_AFTER_S, cq.CLEAR_S, cq.FINAL), flush=True)
try:
    while True:
        line = f.readline()
        if not line:
            if STATE and not os.path.exists(STATE):
                print('recording stopped (state file gone)')
                break
            time.sleep(0.2)
            continue
        if 'BLACK BOX LOG OPENED' in line:  # receiver restarted: start from nothing
            qv = cq.Quality()
        qv.feed(line)
        if '[MESH_RX] map ' in line:
            m = re.search(r'recv_time=([\d.]+)', line)
            if m:
                maps = (maps + [float(m.group(1))])[-2:]
            continue
        if '[REPORT] ' not in line:
            continue
        try:
            r = json.loads(line.split('[REPORT] ', 1)[1])
        except ValueError:
            continue
        now = time.time()
        if n % 2 == 0:                       # TQ every 2 s (BATMAN updates it about every 1-2 s)
            tq = local_tq()
            if tq != 'unknown':              # local table wins: the receiver's REPORT TQ is often null
                qv.tq, qv.tq_t, qv.tq_seen, qv.tq_from_report = tq, now, True, False
        v2 = qv.row(now)
        level, raised, cleared = ws.update(v2)
        if n < GRACE:
            raised, cleared = [], []
        elif n == GRACE:                     # grace over: announce what is still active
            raised = sorted(set(raised) | ws.active)
        for name in raised:
            col = ('WARNING' if name in cq.WARN_CONDS else 'DEPLOY' if name == 'DEPLOY'
                   else 'ROVER' if name in ('ROVER', 'OFF') else 'WATCH')
            note('%s>>> %s started: %s%s' % (COLOR[col], name, cq.TEXT.get(name, name), RESET))
        for name in cleared:
            note('<<< %s ended' % name)
        if n >= GRACE and level != level_prev:
            note('%s=== LEVEL %s -> %s%s' % (COLOR.get(level, ''), level_prev, level, RESET))
            level_prev = level
        if n % 20 == 0:
            print(HDR, flush=True)
        n += 1
        d = dist['row'] or {}
        if maps and now - maps[-1] < 1.0 and len(maps) == 2:
            g = maps[1] - maps[0]                    # a map arrived in this second: the completed gap
        else:
            g = now - maps[-1] if maps else math.nan  # open gap, counts up while no map arrives
        gap = '-' if math.isnan(g) else '%.2f' % g
        ml = cs.f(r.get('map_latency_avg_ms'))
        last_ml = ml if not math.isnan(ml) else last_ml
        st = cs.row_terms(r.get('tf_latency_avg_ms'), r.get('tf_pdr_percent'), last_ml, g)
        qq = ' '.join('%5.2f' % cs.q(st, nm) for nm in QN)
        print('%-8s %s%-7s%s %4s %5s %6s | %4s %6s %8s %8s %7s %3s %6s %3s %3s | %s %2s | %7s %7s %7s %6s' % (
            time.strftime('%H:%M:%S'), COLOR.get(level, ''), level, RESET, num(v2['q'], '%.2f'),
            num(v2['tf_lat_p95_ms'], '%.0f'), num(v2['tf_pdr_ot'], '%.1f'), num(r.get('span_sec'), '%.0fs'),
            num(r.get('pdr_percent'), '%.1f'), num(r.get('latency_avg_ms'), '%.1f'),
            num(r.get('latency_max_ms'), '%.1f'),
            num(r.get('throughput_kbytes_per_sec'), '%.2f'),
            'YES' if r.get('map_active') else 'no', gap,
            r.get('hop_count') if r.get('hop_count') is not None else '-',
            r.get('tq') if r.get('tq') is not None else '-',
            qq, cs.k_of(g) if not math.isnan(g) else '-',
            d.get('odom_dist_m', '-'), d.get('slam_dist_m') or '-', d.get('path_m', '-'),
            d.get('speed_mps', '-')), flush=True)
except KeyboardInterrupt:
    print()
finally:
    if child['p'] is not None:              # never leave the ssh to the Pi running
        child['p'].terminate()
