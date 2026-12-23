#!/usr/bin/env python3
"""LIVE COMMUNICATION MONITOR (laptop terminal, 2026-12-22): one line per second with the quality v2 metrics,
the score Q and the warning level, plus a clear message whenever a warning starts or ends, from the early
WATCH through WARNING to DEPLOY (the relay-deployment backstop, map age > 7 s). Reads the receiver's black-box
log (no ROS, no extra traffic over the mesh); all values from comm_quality.py (same code as the merge and the
calibration). Distances: newest row of the Pi's distance logger (ssh tail, ~100 bytes/s), if given.
Usage: comm_monitor.py BLACKBOX_LOG [PI_DISTANCE_CSV] [STATE_FILE] [EVENTS_LOG]
Ends with Ctrl+C, or by itself when STATE_FILE disappears (the recording was stopped).
DEPLOY -> rover HOLD 10 s -> resume, or "DEPLOY RELAY NOW" and wait for node1 (deploy_manager.py, 2026-12-23)."""
import os, re, signal, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_quality as cq
from deploy_manager import DeployManager

BB = sys.argv[1]
PI_CSV = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != '-' else ''
STATE = sys.argv[3] if len(sys.argv) > 3 else ''
EVLOG = sys.argv[4] if len(sys.argv) > 4 else ''
PI = 'fyp@192.168.123.2'
EXPLORER_MAC = '2c:cf:67:34:1d:9c'


def local_tq():
    """TQ of the explorer from this laptop's own BATMAN table (no traffic over the mesh); None = no route."""
    try:
        p = subprocess.run(['sudo', '-n', 'batctl', 'o'], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    out = p.stdout
    if p.returncode != 0 or 'Originator' not in out:
        return 'unknown'                     # cannot read the table: leave TQ to the receiver's REPORT
    for ln in out.splitlines():
        f = ln.replace('*', ' ').replace('(', ' ').replace(')', ' ').split()
        if len(f) >= 4 and f[0] == EXPLORER_MAC and f[2].isdigit():
            return int(f[2])
    return None
COLOR = {'OK': '\033[32m', 'WATCH': '\033[33m', 'WARNING': '\033[1;31m', 'DEPLOY': '\033[1;37;41m',
         'ROVER': '\033[35m', 'OFF': '\033[36m'}
RESET = '\033[0m'
dist = {'row': None, 'cols': None}


def _stop(*_):
    raise KeyboardInterrupt


signal.signal(signal.SIGINT, _stop)          # also when started from a background shell (SIGINT ignored there)
signal.signal(signal.SIGTERM, _stop)
child = {'p': None}


def follow_distance():
    try:
        p = subprocess.Popen(['ssh', '-o', 'ConnectTimeout=8', PI, 'tail -n +1 -F ' + PI_CSV], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)
        child['p'] = p
    except OSError:
        return
    for line in p.stdout:
        f = line.strip().split(',')
        if f and f[0] == 'timestamp':
            dist['cols'] = f
        elif dist['cols'] and len(f) == len(dist['cols']):
            dist['row'] = dict(zip(dist['cols'], f))


def fmt(v, f):
    return f % v if isinstance(v, (int, float)) else '-'


def note(msg):
    line = '%s  %s' % (time.strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    if EVLOG:
        with open(EVLOG, 'a') as fh:
            fh.write(re.sub(r'\033\[[0-9;]*m', '', line) + '\n')


HDR = '%-8s %-8s %5s | %6s %6s %3s %7s | %6s %7s | %4s | %6s %6s' % (
    'time', 'level', 'Q', 'mapage', 'gap_s', 'k', 'maplat', 'TFpdr', 'TFp95', 'TQ', 'dist', 'path')
if PI_CSV:
    threading.Thread(target=follow_distance, daemon=True).start()
while not os.path.exists(BB):
    time.sleep(0.5)
fh = open(BB, errors='replace')
size = os.path.getsize(BB)
fh.seek(max(0, size - 3_000_000))            # some history: the last map arrivals and TF before now
if size > 3_000_000:
    fh.readline()
q, ws = cq.Quality(), cq.WarningState()
for line in fh:                              # catch up without printing
    if 'BLACK BOX LOG OPENED' in line:       # this receiver's own start: older maps/TF do not count
        q = cq.Quality()
    q.feed(line)
print('LIVE COMMUNICATION QUALITY v2 (1 line/s). Q = %s weights; levels: WATCH (early) -> WARNING -> DEPLOY '
      '(map age > %.0f s).  Ctrl+C = stop' % (cq.FINAL, cq.THRESH['deploy_map_age_s']), flush=True)
print('thresholds: WATCH Q<%.2f or TQ<%d (%d s) | WARNING Q<%.2f or 2+ of: TF p95>%d ms, TF PDR<%d %%, map lat>%d ms, '
      'TQ<%d (%d s) | clear after %d s' % (cq.THRESH['q_watch'], cq.THRESH['tq_watch'], cq.PERSIST_WATCH_S,
      cq.THRESH['q_warn'], cq.THRESH['tf_lat_p95_ms'], cq.THRESH['tf_pdr_ot'], cq.THRESH['map_lat_ms'],
      cq.THRESH['tq_hard'], cq.PERSIST_S, cq.CLEAR_S), flush=True)
n, level_prev, next_t = 0, 'OK', time.time() + 1.0
dm = DeployManager()                         # HOLD / relay procedure on DEPLOY (sends /rover/hold_cmd)
print('deploy procedure: %s' % ('ON - DEPLOY -> rover holds 10 s -> resume, or DEPLOY RELAY NOW' if dm.ok
      else 'OFF (no ROS)'), flush=True)
try:
    while True:
        line = fh.readline()
        if line:
            q.feed(line)
            continue
        now = time.time()
        if now < next_t:
            if STATE and not os.path.exists(STATE):
                print('recording stopped')
                break
            time.sleep(0.05)
            continue
        next_t = next_t + 1.0 if now - next_t < 1.0 else now + 1.0   # behind (slow loop): skip, no double lines
        if n % 2 == 0:                       # TQ every 2 s (BATMAN updates it about every 1-2 s)
            tq = local_tq()
            if tq != 'unknown':              # local table wins: the receiver's REPORT TQ (often null) flipped it
                q.tq, q.tq_t, q.tq_seen, q.tq_from_report = tq, now, True, False
        r = q.row(now)
        level, raised, cleared = ws.update(r)
        grace = n < 8                        # start-up grace: the stream is still starting, no messages
        if grace:
            raised, cleared = [], []
        elif n == 8:                         # grace over: announce what is still active
            raised = sorted(set(raised) | ws.active)
        for name in raised:
            note('%s>>> %s started: %s%s' % (COLOR.get('WARNING' if name in ('Q_WARN',) + cq.HARD else
                 'DEPLOY' if name == 'DEPLOY' else 'ROVER' if name in ('ROVER', 'OFF') else 'WATCH'),
                 name, cq.TEXT.get(name, name), RESET))
        for name in cleared:
            note('<<< %s ended' % name)
        if not grace and level != level_prev:
            note('%s=== LEVEL %s -> %s%s' % (COLOR.get(level, ''), level_prev, level, RESET))
            level_prev = level
        msgs, tag = dm.update('OK' if grace else level, r, now, n)
        for col, msg in msgs:
            note('%s%s%s' % (COLOR.get(col, ''), msg, RESET))
        if n % 20 == 0:
            print(HDR, flush=True)
        n += 1
        d = dist['row'] or {}
        k = cq.k_of(r['map_gap_s']) if r['map_gap_s'] is not None else None
        print('%-8s %s%-8s%s %5s | %6s %6s %3s %7s | %6s %7s | %4s | %6s %6s%s' % (
            time.strftime('%H:%M:%S'), COLOR.get(level, ''), level, RESET, fmt(r['q'], '%.2f'),
            fmt(r['map_age_s'], '%.1f'), fmt(r['map_gap_s'], '%.1f'), fmt(k, '%d'), fmt(r['map_lat_ms'], '%.0f'),
            fmt(r['tf_pdr_ot'], '%.1f'), fmt(r['tf_lat_p95_ms'], '%.0f'), fmt(r['tq'], '%d'),
            d.get('odom_dist_m', '-')[:6], d.get('path_m', '-')[:6], '  ' + tag if tag else ''), flush=True)
except KeyboardInterrupt:
    print()
finally:
    dm.close()
    if child['p'] is not None:
        child['p'].terminate()
