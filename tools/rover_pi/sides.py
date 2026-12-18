#!/usr/bin/env python3
"""WHEELS LIFTED. Left side only 4 s, then right side only 4 s (closed loop, 0.3 m/s).
Pass: left only -> LF + LR move, RF + RR ~0;  right only -> RF + RR move, LF + LR ~0.
Usage: ./sides.py [speed]"""
import sys
from rover_link import run_phases
v = float(sys.argv[1]) if len(sys.argv) > 1 else 0.3
run_phases("sides", [("LEFT only", "S,%.3f,0" % v, 4.0), ("pause", "S,0,0", 2.0),
                     ("RIGHT only", "S,0,%.3f" % v, 4.0), ("stop", "S,0,0", 2.0)])
