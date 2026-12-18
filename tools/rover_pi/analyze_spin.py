#!/usr/bin/env python3
"""Timeline of a spin log: gyro turn rate every 0.25 s per spin (shows fading / stick-slip / jerks).
Usage: ./analyze_spin.py logs/spin_XXXX.csv"""
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
imu = [(float(r["t"]), float(r["a"])) for r in rows if r["src"] == "imu"]
names = ["L1.0", "R1.0", "L1.5", "R1.5", "L2.0", "R2.0", "ARC"]
for i, n in enumerate(names):
    ts = 6.0 + i * 6.0; seg = []
    for k in range(-1, 20):
        a = ts + k * 0.25; g = [x for t, x in imu if a <= t < a + 0.25]
        seg.append(sum(g) / len(g) if g else float("nan"))
    if all(x != x for x in seg): break
    print("%-5s gyro rad/s per 0.25 s: %s" % (n, " ".join("%+.1f" % x for x in seg)))
