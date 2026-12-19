#!/usr/bin/env python3
"""LIVE VIEW of a mesh recording (laptop terminal), one line per second, while the CSVs are written:
the receiver's per-second report (6 s rolling window, same values as its CSV row, read from its black-box log, no ROS) and the
newest row of the Pi's distance logger (ssh 'tail -F' of its CSV: ~100 bytes/s over the mesh).
Usage: mesh_live.py BLACKBOX_LOG [PI_DISTANCE_CSV] [STATE_FILE]
Ends with Ctrl+C, or by itself when STATE_FILE disappears (mesh_collect.sh stop in another terminal)."""
import json, math, os, re, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_score as cs

BB = sys.argv[1]
PI_CSV = sys.argv[2] if len(sys.argv) > 2 else ''
STATE = sys.argv[3] if len(sys.argv) > 3 else ''
PI = 'fyp@192.168.123.2'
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
HDR = ('%-8s %4s %6s %8s %8s %7s %3s %6s %3s %3s | %s %2s | %7s %7s %7s %6s'
       % ('time', 'win', 'PDR%', 'lat_avg', 'lat_max', 'kB/s', 'map', 'gap_s', 'hop', 'TQ', QH, 'k',
          'odom_d', 'slam_d', 'path', 'v'))
if PI_CSV:
    threading.Thread(target=follow_distance, daemon=True).start()
while not os.path.exists(BB):
    time.sleep(0.5)
f = open(BB)
f.seek(0, os.SEEK_END)                      # only reports from now on
n = 0
maps = []                                   # receive times of map arrivals (receiver's MESH_RX map lines)
last_ml = math.nan                          # last known map latency (a window without a map keeps it)
print('LIVE: 1 line per second, rolling 6 s window (Ctrl+C = stop + save).  distances in m, latency in ms', flush=True)
try:
    while True:
        line = f.readline()
        if not line:
            if STATE and not os.path.exists(STATE):
                print('recording stopped (state file gone)')
                break
            time.sleep(0.2)
            continue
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
        if n % 20 == 0:
            print(HDR, flush=True)
        n += 1
        d = dist['row'] or {}
        now = time.time()
        if maps and now - maps[-1] < 1.0 and len(maps) == 2:
            g = maps[1] - maps[0]                    # a map arrived in this second: the completed gap
        else:
            g = now - maps[-1] if maps else math.nan  # open gap, counts up while no map arrives
        gap = '-' if math.isnan(g) else '%.2f' % g
        ml = cs.f(r.get('map_latency_avg_ms'))
        last_ml = ml if not math.isnan(ml) else last_ml
        st = cs.row_terms(r.get('tf_latency_avg_ms'), r.get('tf_pdr_percent'), last_ml, g)
        qq = ' '.join('%5.2f' % cs.q(st, nm) for nm in QN)
        print('%-8s %4s %6s %8s %8s %7s %3s %6s %3s %3s | %s %2s | %7s %7s %7s %6s' % (
            time.strftime('%H:%M:%S'), num(r.get('span_sec'), '%.0fs'),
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
