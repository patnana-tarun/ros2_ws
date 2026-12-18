#!/usr/bin/env python3
"""WHEELS LIFTED. All wheels forward 5 s, pause, backward 5 s (closed loop).
Pass: all 4 wheels within ~10 % in both directions, PWM steady mid-range.
Usage: ./fwd_rev.py [speed] [--fwd-only]"""
import sys
from rover_link import run_phases
args = [a for a in sys.argv[1:] if not a.startswith("--")]
v = float(args[0]) if args else 0.3
ph = [("FORWARD", "S,%.3f,%.3f" % (v, v), 5.0), ("stop", "S,0,0", 2.0)]
if "--fwd-only" not in sys.argv:
    ph += [("BACKWARD", "S,%.3f,%.3f" % (-v, -v), 5.0), ("stop2", "S,0,0", 2.0)]
run_phases("fwd_rev", ph)
