#!/usr/bin/env python3
"""FLOOR straight-line test: does the rover drive straight? (raw serial, no ROS; 2026-12-19)
Forward 4 s, stop, back 4 s, stop - once with the ESP32 heading hold OFF, once ON ('y' toggles it).
Per leg: heading change (gyro), sideways drift at the end of the leg (encoder distance x gyro
heading), distance, mean side speeds and PWMs. Needs ~1.5 m clear in front of the rover.
Usage: ./straight_test.py [speed=0.25] [--on-only]"""
import math
import sys
from rover_link import Link

args = [a for a in sys.argv[1:] if not a.startswith("--")]
V = float(args[0]) if args else 0.25
LEG, PAUSE = 4.0, 2.0
L = Link(); L.wait_boot(settle=4.0)
modes = ["ON"] if "--on-only" in sys.argv else ["OFF", "ON"]
marks = []
try:
    hold_on = True                                   # firmware default
    for mode in modes:
        if (mode == "ON") != hold_on:
            L.s.write(b"y"); hold_on = not hold_on
            L.pump("S,0,0", 0.5)
        for name, v in (("forward", V), ("back", -V)):
            a = len(L.T); L.pump("S,%.3f,%.3f" % (v, v), LEG); b = len(L.T)
            marks.append((mode, name, a, b)); L.pump("S,0,0", PAUSE)
    if not hold_on:
        L.s.write(b"y")                              # leave it ON
finally:
    L.close()

print("speed %.2f m/s, %.0f s per leg" % (V, LEG))
print(" hold | leg     | heading change | sideways drift | distance | side speed L / R m/s | PWM L / R")
res = {}
for mode, name, a, b in marks:
    rows = L.T[a:b]
    psi = lat = dist = 0.0
    sl = sr = pl = pr = 0.0
    for (t0, r0), (t1, r1) in zip(rows, rows[1:]):
        dt = t1 - t0
        gz = float(r1[8])
        psi += gz * dt
        d = [(float(r1[2 + i]) - float(r0[2 + i])) / 1e6 for i in range(4)]
        ds = sum(d) / 4
        dist += ds
        lat += ds * math.sin(psi)
        sl += (d[0] + d[1]) / 2; sr += (d[2] + d[3]) / 2
        pl += abs(float(r1[12])); pr += abs(float(r1[13]))
    n = max(len(rows) - 1, 1); T = rows[-1][0] - rows[0][0] if len(rows) > 1 else 1
    res[(mode, name)] = (math.degrees(psi), lat)
    print(" %-4s | %-7s |   %+6.1f deg   |   %+6.3f m     | %+6.2f m | %+6.3f / %+6.3f    | %3.0f / %3.0f"
          % (mode, name, math.degrees(psi), lat, dist, sl / T, sr / T, pl / n, pr / n))
for name in ("forward", "back"):
    if ("OFF", name) in res and ("ON", name) in res:
        print("%-7s: heading change %.1f -> %.1f deg, drift %.3f -> %.3f m" % (
            name, abs(res[("OFF", name)][0]), abs(res[("ON", name)][0]),
            abs(res[("OFF", name)][1]), abs(res[("ON", name)][1])))
print("(+ heading / drift = to the LEFT)")
for t, m in L.msgs:
    if any(k in m for k in ("heading hold", "FAULT", "re-kick", "REJECTED")):
        print("ESP32 %5.1f s: %s" % (t, m))
L.save("straight_test")
