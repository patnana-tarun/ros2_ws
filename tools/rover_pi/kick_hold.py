#!/usr/bin/env python3
"""FLOOR, open loop: KICK START test. Does a short high-PWM kick let the rover then HOLD a low PWM?

Per trial: kick at --kick PWM for --kick-s s, drop to the HOLD PWM for --hold-s s, stop, pause.
Speed = encoder counts over the last 1.0 s of the hold (steady part). Holds go down
(default 92 86 82 78 74 70); after 2 trials in a row where a side stalls, the direction ends.
Forward trials first, then the same in reverse (drives back). ~0.2 m per trial.

Raw serial, no ROS, bench keys of the main firmware. Opening the port resets the ESP32: rover STILL.
Usage: ./kick_hold.py [--kick 112] [--kick-s 0.4] [--hold-s 1.5] [--holds 92,86,82,78,74,70] [--fwd-only]
       ./kick_hold.py --dry     (kick 50, holds 40: nothing turns, checks the tool)
"""
import argparse
import sys
import time

from low_speed_ramp import Bench, MPC, log_path


def trial(b, dkey, kick, kick_s, hold, hold_s):
    b.key("0", "Open-loop PWM = 0")
    b.key(dkey, "BOTH SIDES")
    pwm = b.set_pwm(0, kick)
    b.pump(kick_s)
    pwm = b.set_pwm(pwm, hold)
    i0 = len(b.rows)
    b.pump(hold_s)
    seg = b.rows[i0:]
    b.key("x", "STOP")
    b.pump(0.8)
    if len(seg) < 10:
        raise RuntimeError("no CSV rows during the hold")
    tb = seg[-1][1][0]
    ra = next(r for _, r in seg if r[0] >= tb - 1000.0)        # last 1.0 s (ESP32 ms clock)
    rb = seg[-1][1]
    dt = max(1e-3, (rb[0] - ra[0]) / 1000.0)
    v = [(rb[20 + i] - ra[20 + i]) * MPC / dt for i in range(4)]
    return v, rb[20:24]


def run_dir(b, dkey, a, holds):
    name = "FORWARD" if dkey == "w" else "REVERSE"
    print("\n%s  kick %d for %.1f s, then hold %.1f s   (speed over the last 1.0 s)" % (name, a.kick, a.kick_s, a.hold_s))
    print(" hold PWM |   LF     LR     RF     RR  m/s |   L      R    | result")
    res, stalls = [], 0
    c0 = b.rows[-1][1][20:24]
    for h in holds:
        v, cnt = trial(b, dkey, a.kick, a.kick_s, h, a.hold_s)
        L, R = (v[0] + v[1]) / 2, (v[2] + v[3]) / 2
        stall = L < 0.02 or R < 0.02
        stalls = stalls + 1 if stall else 0
        dist = max(abs(c - c0[i]) for i, c in enumerate(cnt)) * MPC
        print("   %3d    | %s | %.3f  %.3f | %s  (%.2f m)" % (
            h, " ".join("%.3f" % x for x in v), L, R,
            "STALL " + " + ".join(n for n, x in (("left", L), ("right", R)) if x < 0.02) if stall else "holds", dist))
        res.append((h, L, R, stall))
        if stalls >= 2:
            print("  -> 2 stalls in a row, direction done")
            break
        if dist >= a.max_dist:
            print("  -> max distance %.1f m" % a.max_dist)
            break
    held = [r for r in res if not r[3]]
    if held:
        h, L, R, _ = held[-1]
        print("  LOWEST HELD: PWM %d -> L %.3f  R %.3f m/s" % (h, L, R))
    else:
        print("  nothing held")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kick", type=int, default=112)
    ap.add_argument("--kick-s", type=float, default=0.4)
    ap.add_argument("--hold-s", type=float, default=1.5)
    ap.add_argument("--holds", default="92,86,82,78,74,70")
    ap.add_argument("--max-dist", type=float, default=1.3)
    ap.add_argument("--fwd-only", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    holds = [int(x) for x in a.holds.split(",")]
    if a.dry:
        a.kick, holds = 50, [40, 36]

    b = Bench()
    rc = 0
    try:
        end = time.time() + 25
        while time.time() < end and len(b.rows) < 10:
            b.pump(0.2, keep=False)
        if len(b.rows) < 10:
            raise RuntimeError("no debug CSV from the ESP32 (main firmware? USB?)")
        print("ESP32 running, waiting for the gyro calibration ...")
        b.pump(3.0, keep=False)
        if int(b.rows[-1][1][1]) != 1:
            b.key("o", "OPEN-LOOP")
        b.key("r", "reset")
        h0 = b.rows[-1][1][28]
        run_dir(b, "w", a, holds)
        print("heading change: %+.1f deg" % (b.rows[-1][1][28] - h0))
        if not a.fwd_only:
            h0 = b.rows[-1][1][28]
            run_dir(b, "s", a, holds)
            print("heading change: %+.1f deg" % (b.rows[-1][1][28] - h0))
    except (RuntimeError, KeyboardInterrupt) as e:
        print("\n!!! %s  -> if the rover still moves: MOTOR SWITCH OFF !!!" % e)
        rc = 2
    finally:
        b.close()
        path = log_path("kick_hold")
        with open(path, "w") as f:
            f.write("t," + ",".join("c%d" % i for i in range(31)) + "\n")
            for t, r in b.rows:
                f.write("%.3f,%s\n" % (t, ",".join("%g" % x for x in r)))
        print("log: %s" % path)
        print("ESP32 FAULT/WATCHDOG lines: %d" % len([m for _, m in b.msgs if "FAULT" in m or "WATCHDOG" in m]))
    sys.exit(rc)


if __name__ == "__main__":
    main()
