#!/usr/bin/env python3
"""Per-PWM table from an open-loop ramp log: mean/min speed of each encoder wheel."""
import sys
from collections import OrderedDict
d = OrderedDict()
for l in open(sys.argv[1]):
    f = l.strip().split(',')
    if len(f) < 20 or not f[1].isdigit():
        continue
    h, mode, pL, pR = f[0], int(f[2]), int(f[11]), int(f[12])
    p = pL if pL else pR
    if mode != 1 or p == 0:
        continue
    e = d.setdefault(abs(p), {'t': h, 'v': [[] for _ in range(4)]})
    for i in range(4):
        e['v'][i].append(float(f[7 + i]))
print("pwm  first_time    LF mean/min      LR mean/min      RF mean/min      RR mean/min   (m/s)")
for p, e in d.items():
    cells = "  ".join(f"{sum(v)/len(v):.3f}/{min(v):.3f}" for v in e['v'])
    print(f"{p:3d}  {e['t']}  {cells}")
