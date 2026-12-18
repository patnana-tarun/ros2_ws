#!/usr/bin/env python3
"""Odometry distance test (step 5): drive forward closed-loop until odometry x reaches DIST,
stop, log the coast, print final odometry. Compare with a tape measure.

Usage:
  drive_dist.py LOGFILE [--dist 1.0] [--target 0.30] [--kp 600] [--max-s 8]

Needs the main firmware with odometry (31-column CSV: x_m is column 26).
Safety: key acks, no-CSV freeze check, any '# FAULT' aborts, time limit.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from floor_ramp import Rover, set_mode            # noqa: E402
from zn_run import set_target, set_kp, check_fault  # noqa: E402

X, Y, HEAD, ENCH = 26, 27, 28, 30


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--dist", type=float, default=1.0)
    ap.add_argument("--target", type=float, default=0.30)
    ap.add_argument("--kp", type=int, default=600)
    ap.add_argument("--max-s", type=float, default=8.0)
    a = ap.parse_args()

    rv = Rover(a.log)
    try:
        rv.pump(0.5)
        if len(rv.latest()) < 31:
            raise RuntimeError("CSV has no odometry columns - flash the odometry firmware")
        set_mode(rv, False)
        rv.expect_ack("x", "STOP")
        set_target(rv, a.target)
        set_kp(rv, a.kp)
        rv.expect_ack("O", "odometry reset")
        rv.pump(0.3)
        n0 = len(rv.msgs)
        c0 = rv.latest()[20:24]
        print(f"driving forward at {a.target:.2f} m/s, Kp {a.kp}, stop at x = {a.dist:.2f} m")
        rv.expect_ack("w", "BOTH SIDES")
        t0 = time.time()
        why = "time limit"
        while time.time() - t0 < a.max_s:
            rv.send(" ")
            rv.pump(0.1)
            check_fault(rv, n0)
            r = rv.latest()
            if time.time() - t0 > 1.0 and r[20:24] == c0:
                raise RuntimeError("no encoder counts after 1 s - motor power off?")
            if r[X] >= a.dist:
                why = f"x reached {r[X]:.3f} m"
                break
        rv.expect_ack("x", "STOP")
        print(f"stopped: {why}")
        rv.pump(2.0)                         # log the coast / soft stop
        r = rv.latest()
        cnt = [int(r[20 + i] - c0[i]) for i in range(4)]
        print(f"\nFINAL odometry: x {r[X]:+.3f} m   y {r[Y]:+.3f} m   heading {r[HEAD]:+.1f} deg"
              f"   (encoder-only heading {r[ENCH]:+.1f} deg)")
        print(f"counts LF LR RF RR: {cnt}  -> m {[round(c * 3.14159265 * 0.0657 / 40, 3) for c in cnt]}")
        print("Now measure the real distance with the tape and compare with x.")
    except RuntimeError as e:
        print(f"\n!!! {e}  -> CUT THE MOTOR POWER if the rover is still moving !!!")
        sys.exit(2)
    finally:
        rv.close()
        print(f"log: {a.log}")


if __name__ == "__main__":
    main()
