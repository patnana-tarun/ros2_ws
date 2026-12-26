#!/usr/bin/env python3
"""TQ LOGGER for the Pi Zero 2W scenario (2026-12-26), run on the LAPTOP by mesh_collect_zero.sh.
Once a second: the laptop's OWN BATMAN table (sudo -n batctl o: local, no traffic over the mesh) -> one CSV row
  time, tq_rover, tq_zero, rover_via, nodes
  (TQ of the best route to the rover / to the Pi Zero, empty = not in the table; next hop to the rover: direct or
   a node MAC; every relay node in the table as MAC=TQ|MAC=TQ)
merge_zero.py --tq reads it for Q-NEW4 (TQ to the rover) and NODE (the relay cycle).
Usage: tq_logger_zero.py OUT.csv [STATE_FILE]     ends on SIGTERM / Ctrl+C, or when STATE_FILE disappears.
A failed batctl call writes no row (the merge then treats the TQ as unknown, not as 'no route')."""
import os, signal, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comm_quality_zero as cz

OUT = sys.argv[1]
STATE = sys.argv[2] if len(sys.argv) > 2 else ''
run = {'on': True}
signal.signal(signal.SIGTERM, lambda *_: run.update(on=False))
new = not os.path.exists(OUT)
with open(OUT, 'a', buffering=1) as f:
    if new:
        f.write('time,tq_rover,tq_zero,rover_via,nodes\n')
    try:
        while run['on']:
            t0 = time.time()
            if STATE and not os.path.exists(STATE):
                break
            try:
                p = subprocess.run(['sudo', '-n', 'batctl', 'o'], capture_output=True, text=True, timeout=2)
                tq = cz.parse_batctl_o(p.stdout) if p.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired):
                tq = None
            if tq is not None:
                f.write('%.3f,%s,%s,%s,%s\n' % (t0, '' if tq['rover'] is None else tq['rover'],
                                                '' if tq['zero'] is None else tq['zero'], tq['via'] or '',
                                                '|'.join('%s=%d' % kv for kv in sorted(tq['nodes'].items()))))
            time.sleep(max(0.0, 1.0 - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
