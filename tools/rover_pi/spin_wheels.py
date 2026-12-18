#!/usr/bin/env python3
"""FLOOR spin test with PER-WHEEL encoder data (raw serial, no ROS).
6 spins: left/right at 1.0, 1.5, 2.0 rad/s (side speed = w * track/2), 4 s each, 2 s pause.
For each spin: every wheel's speed (LF LR RF RR), the gyro turn rate, and the effective track
  = (right side speed - left side speed) / gyro rate.
A wheel that jams on the floor shows up as a low speed; a wheel that spins but does not push
shows up only as a low gyro rate.   Usage: ./spin_wheels.py [track_for_commands=0.376]"""
import sys
from rover_link import Link
TRACK = float(sys.argv[1]) if len(sys.argv) > 1 else 0.376
RUNS = [1.0, -1.0, 1.5, -1.5, 2.0, -2.0]
L = Link(); L.wait_boot(settle=4.0)
marks = []
try:
    for w in RUNS:
        v = w * TRACK / 2
        a = len(L.T); L.pump("S,%.3f,%.3f" % (-v, v), 4.0); b = len(L.T)
        marks.append((w, a, b)); L.pump("S,0,0", 2.0)
finally:
    L.close()
print("track for commands %.3f m" % TRACK)
print(" spin   |   LF m/s   LR m/s   RF m/s   RR m/s | gyro rad/s | eff. track | turned deg")
res = []
for w, a, b in marks:
    rows = [r for t, r in L.T[a:b] if t > L.T[a][0] + 1.5]          # steady part (skip 1.5 s)
    if len(rows) < 10:
        print(" %+4.1f   | no data" % w); continue
    dt = (int(rows[-1][1]) - int(rows[0][1])) / 1000.0
    sp = [(y - x) / 1e6 / dt for x, y in zip(Link.travel(rows[0]), Link.travel(rows[-1]))]
    gz = sum(float(r[8]) for r in rows) / len(rows)
    allr = [r for t, r in L.T[a:b]]
    turned = sum(float(r[8]) for r in allr) * 0.02 * 57.3
    vl, vr = (sp[0] + sp[1]) / 2, (sp[2] + sp[3]) / 2
    tr = (vr - vl) / gz if abs(gz) > 0.05 else float("nan")
    res.append((w, tr))
    print(" %+4.1f   | %+7.3f  %+7.3f  %+7.3f  %+7.3f |   %+6.2f   |  %6.3f m  |  %+6.0f" % (w, *sp, gz, tr, turned))
best = [tr for w, tr in res if abs(w) >= 2.0 and tr == tr]
if best:
    print("EFFECTIVE TRACK at 2.0 rad/s: %.3f m  (left %s, right %s)" % (sum(best) / len(best),
          "%.3f" % res[4][1] if len(res) > 4 else "-", "%.3f" % res[5][1] if len(res) > 5 else "-"))
L.print_messages(); L.save("spin_wheels")
