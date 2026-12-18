#!/usr/bin/env python3
"""Pi-link drive check (WHEELS LIFTED): S,v,v for N s, then stop.
Reports wheel speeds over the last 3 s, stop time, telemetry count, gyro at rest.
Usage: ./drive.py [speed=0.3] [seconds=5]"""
import sys
from rover_link import Link
v = float(sys.argv[1]) if len(sys.argv) > 1 else 0.3
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
L = Link(); L.wait_boot()
rest = [float(r[8]) for t, r in L.T[-100:]]
a = len(L.T); L.pump("S,%.3f,%.3f" % (v, v), secs); t_stop = L.now(); b = len(L.T)
L.pump("S,0,0", 2.5); L.close()
d = [r for t, r in L.T[a:b] if t > L.T[a][0] + 2.0]
if len(d) > 2:
    dt = (int(d[-1][1]) - int(d[0][1])) / 1000.0
    sp = [(y - x) / 1e6 / dt for x, y in zip(Link.travel(d[0]), Link.travel(d[-1]))]
    pl = [int(r[12]) for r in d]; pr = [int(r[13]) for r in d]
    print("wheel m/s  LF %.3f  LR %.3f  RF %.3f  RR %.3f | sides L %.3f R %.3f | PWM L %d..%d R %d..%d" % (
        *sp, (sp[0] + sp[1]) / 2, (sp[2] + sp[3]) / 2, min(pl), max(pl), min(pr), max(pr)))
zero = next((round(t - t_stop, 2) for t, r in L.T[b:] if r[12] == "0" and r[13] == "0"), None)
print("stop: PWM 0 after %s s | T lines %d | gyro z at rest %+.2f deg/s" % (zero, len(L.T), sum(rest) / max(1, len(rest)) * 57.3))
L.print_messages(); L.save("drive")
