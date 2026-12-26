#!/usr/bin/env python3
"""RELAY COUNTERS (runs on each mesh node, started by node_capture.sh): one CSV row per second with the
numbers that tell WHERE packets are lost on the relay:
  qdisc_*     the Wi-Fi send queue (tc -s qdisc): packets sent / DROPPED by the queue / waiting (backlog).
              Drops here = the relay itself threw the packet away (traffic, not signal).
  wlan_*      wlan0 driver counters: rx/tx packets, tx_errors and tx_dropped (driver gave up).
  bat_*       BATMAN counters: forward = frames passed on, frag_fwd = BATMAN fragments passed on.
  tq_rover / tq_laptop   BATMAN link quality from the relay to each neighbour (0-255, blank = no route).
  level       signal level from /proc/net/wireless (if the driver reports it).
Counters are totals since boot; relay_analyze.py takes the differences per second/minute.
Usage: relay_counters.py OUT.csv ROVER_MAC LAPTOP_MAC [IFACE]      (Ctrl+C / SIGTERM = stop)"""
import csv, os, re, signal, subprocess, sys, time

OUT, ROVER, LAPTOP = sys.argv[1], sys.argv[2].lower(), sys.argv[3].lower()
IF = sys.argv[4] if len(sys.argv) > 4 else 'wlan0'
BATCTL = ['sudo', '-n', '/usr/sbin/batctl']    # 'batctl o' needs root on the relay
TC = '/usr/sbin/tc'
STAT = '/sys/class/net/%s/statistics/' % IF
COLS = ['time', 'datetime',
        'qdisc_sent_pkt', 'qdisc_dropped', 'qdisc_overlimits', 'qdisc_requeues', 'qdisc_backlog_pkt',
        'band0_sent', 'band0_dropped', 'band0_backlog', 'band1_sent', 'band1_dropped', 'band1_backlog',
        'wlan_rx_packets', 'wlan_tx_packets', 'wlan_rx_dropped', 'wlan_tx_dropped', 'wlan_tx_errors',
        'bat_forward', 'bat_frag_fwd', 'bat_frag_rx', 'bat_frag_tx', 'bat_rx', 'bat_tx',
        'tq_rover', 'tq_laptop', 'rover_via', 'laptop_via', 'level']
run = {'on': True}


def stop(*_):
    run['on'] = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def qdisc(r):
    """Root queue totals + the first two child queues (band 0 / band 1 when mesh_prio.sh is applied)."""
    out = sh([TC, '-s', 'qdisc', 'show', 'dev', IF])
    blocks = re.split(r'\n(?=qdisc )', out.strip())
    kids = []
    for b in blocks:
        m = re.search(r'Sent \d+ bytes (\d+) pkt \(dropped (\d+), overlimits (\d+) requeues (\d+)\)', b)
        bl = re.search(r'backlog \S+ (\d+)p', b)
        if not m:
            continue
        v = [int(x) for x in m.groups()] + [int(bl.group(1)) if bl else 0]
        if ' root ' in b.split('\n')[0]:
            r['qdisc_sent_pkt'], r['qdisc_dropped'], r['qdisc_overlimits'], r['qdisc_requeues'], \
                r['qdisc_backlog_pkt'] = v
        elif ' parent 1:' in b.split('\n')[0]:
            kids.append((b.split('\n')[0], v))
    kids.sort(key=lambda k: re.search(r'parent 1:(\d+)', k[0]).group(1))
    for i, (_, v) in enumerate(kids[:2]):
        r['band%d_sent' % i], r['band%d_dropped' % i], r['band%d_backlog' % i] = v[0], v[1], v[4]


def wlan(r):
    for c in ('rx_packets', 'tx_packets', 'rx_dropped', 'tx_dropped', 'tx_errors'):
        try:
            r['wlan_' + c] = int(open(STAT + c).read())
        except (OSError, ValueError):
            pass


def batman(r):
    for ln in sh(BATCTL + ['s']).splitlines():
        k, _, v = ln.strip().partition(':')
        if k in ('forward', 'frag_fwd', 'frag_rx', 'frag_tx', 'rx', 'tx'):
            r['bat_' + k] = v.strip()
    for ln in sh(BATCTL + ['o']).splitlines():
        if '*' not in ln:                         # only the best route to each originator
            continue
        f = ln.replace('*', ' ').replace('(', ' ').replace(')', ' ').split()
        if len(f) >= 4 and f[2].isdigit():
            if f[0] == ROVER:
                r['tq_rover'], r['rover_via'] = f[2], ('direct' if f[3] == ROVER else f[3])
            elif f[0] == LAPTOP:
                r['tq_laptop'], r['laptop_via'] = f[2], ('direct' if f[3] == LAPTOP else f[3])


def level(r):
    try:
        for ln in open('/proc/net/wireless'):
            if ln.strip().startswith(IF + ':'):
                r['level'] = ln.split()[3].rstrip('.')
    except OSError:
        pass


new = not os.path.exists(OUT)
with open(OUT, 'a', newline='') as fh:
    w = csv.DictWriter(fh, COLS)
    if new:
        w.writeheader()
    nxt = time.time()
    while run['on']:
        t = time.time()
        r = {'time': '%.3f' % t, 'datetime': time.strftime('%H:%M:%S', time.localtime(t))}
        qdisc(r)
        wlan(r)
        batman(r)
        level(r)
        w.writerow(r)
        fh.flush()
        nxt += 1.0
        time.sleep(max(0.0, nxt - time.time()))
