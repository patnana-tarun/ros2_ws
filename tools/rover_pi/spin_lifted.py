#!/usr/bin/env python3
"""WHEELS LIFTED. Left spin 4 s (left back, right fwd), then right spin 4 s.
Watch the MIDDLE wheels (no encoders): each must turn with its side.
Pass: the 4 encoders mirror each other between the two spins (within ~10 %).
Usage: ./spin_lifted.py [speed]"""
import sys
from rover_link import run_phases
v = float(sys.argv[1]) if len(sys.argv) > 1 else 0.3
run_phases("spin_lifted", [("LEFT spin", "S,%.3f,%.3f" % (-v, v), 4.0), ("pause", "S,0,0", 3.0),
                           ("RIGHT spin", "S,%.3f,%.3f" % (v, -v), 4.0), ("stop", "S,0,0", 2.0)])
