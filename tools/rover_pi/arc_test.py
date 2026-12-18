#!/usr/bin/env python3
"""FLOOR ARC test with PER-WHEEL encoder data + gyro (raw serial, no ROS). Turning while moving, at
Nav2 rates (vx <= 0.2 m/s, wz <= 0.6 rad/s). Each arc is driven FORWARD, then BACK along the same
curve (v and w both negated) -> the rover ends near its start. 3 s per leg, 1.5 s pause.
Arcs (v m/s, w rad/s): (0.20, +-0.3), (0.20, +-0.6), (0.15, +-0.6); side speed = v -+ w * track/2.
Per leg: commanded side speeds, every wheel's speed (steady part, after 1 s), gyro rate vs command,
effective track = (right - left measured) / gyro, degrees turned, jammed wheels (< 20 % of its side).
PASS per leg: turns the commanded way at >= 50 % of the commanded rate, no jammed wheel.
Needs ~1.5 m clear around the rover. Usage: ./arc_test.py [track_for_commands=0.376]"""
import sys
from rover_link import Link
TRACK = float(sys.argv[1]) if len(sys.argv) > 1 else 0.376
ARCS = [(0.20, 0.3), (0.20, -0.3), (0.20, 0.6), (0.20, -0.6), (0.15, 0.6), (0.15, -0.6)]
LEG, PAUSE = 3.0, 1.5
L = Link(); L.wait_boot(settle=4.0)
marks = []
try:
    for v, w in ARCS:
        for d in (1, -1):                       # forward along the arc, then back along it
            vv, ww = d * v, d * w
            sl, sr = vv - ww * TRACK / 2, vv + ww * TRACK / 2
            a = len(L.T); L.pump("S,%.3f,%.3f" % (sl, sr), LEG); b = len(L.T)
            marks.append((vv, ww, sl, sr, a, b)); L.pump("S,0,0", PAUSE)
finally:
    L.close()
print("track for commands %.3f m | left turn = +w" % TRACK)
print("  v     w   | cmd L/R m/s     |   LF      LR      RF      RR   m/s | gyro rad/s (%%cmd) | eff.track | turned | result")
npass = 0
for vv, ww, sl, sr, a, b in marks:
    rows = [r for t, r in L.T[a:b] if t > L.T[a][0] + 1.0]
    if len(rows) < 10:
        print("%+5.2f %+5.2f | no data" % (vv, ww)); continue
    dt = (int(rows[-1][1]) - int(rows[0][1])) / 1000.0
    sp = [(y - x) / 1e6 / dt for x, y in zip(Link.travel(rows[0]), Link.travel(rows[-1]))]
    gz = sum(float(r[8]) for r in rows) / len(rows)
    turned = sum(float(r[8]) for t, r in L.T[a:b]) * 0.02 * 57.3
    vl, vr = (sp[0] + sp[1]) / 2, (sp[2] + sp[3]) / 2
    tr = (vr - vl) / gz if abs(gz) > 0.05 else float("nan")
    jam = [n for n, s, c in zip(("LF", "LR", "RF", "RR"), sp, (sl, sl, sr, sr))
           if abs(c) >= 0.05 and abs(s) < 0.2 * abs(c)]
    pct = gz / ww * 100
    ok = pct >= 50 and not jam
    npass += ok
    print("%+5.2f %+5.2f | %+6.3f %+6.3f | %+6.3f  %+6.3f  %+6.3f  %+6.3f | %+5.2f (%4.0f%%)      | %6.3f m | %+5.0f  | %s"
          % (vv, ww, sl, sr, *sp, gz, pct, tr, turned, "PASS" if ok else "FAIL" + (" jam " + ",".join(jam) if jam else " slow")))
print("ARC TEST: %d / %d legs PASS" % (npass, len(marks)))
L.print_messages(); L.save("arc_test")
