#!/usr/bin/env python3
"""FLOOR, open loop: kick start, then hold ONE low PWM as long as possible. How far / how long does it roll?

Kick --kick PWM for --kick-s s, then hold --pwm until a side STALLS (no encoder count on both of its
wheels for 1 s), --max-dist m, or --max-s s. Prints the speed every second, time + distance until
the stall. Forward first, then reverse (drives back).
Raw serial, no ROS, bench keys of the main firmware. Opening the port resets the ESP32: rover STILL.
Usage: ./long_hold.py [--pwm 80] [--kick 112] [--kick-s 0.4] [--max-dist 1.2] [--max-s 40] [--fwd-only]
       ./long_hold.py --dry      (kick 50, hold 40: nothing turns, checks the tool)
"""
import argparse
import sys
import time

from low_speed_ramp import Bench, MPC, log_path


def hold_run(b, dkey, a):
    name = "FORWARD" if dkey == "w" else "REVERSE"
    b.key("0", "Open-loop PWM = 0")
    b.key(dkey, "BOTH SIDES")
    pwm = b.set_pwm(0, a.kick)
    b.pump(a.kick_s)
    c0 = b.rows[-1][1][20:24]
    pwm = b.set_pwm(pwm, a.pwm)
    t0 = b.rows[-1][1][0]                                   # ESP32 ms clock at the start of the hold
    print("\n%s  kick %d for %.1f s, then hold PWM %d" % (name, a.kick, a.kick_s, a.pwm))
    print("   t s |   LF     LR     RF     RR  m/s (last 1 s) |  dist m")
    why, last_print = "", t0
    side_last_move = [t0, t0]
    prev = list(c0)
    while True:
        b.pump(0.1)
        r = b.rows[-1][1]
        now = r[0]
        cnt = r[20:24]
        for sd in (0, 1):
            if cnt[2 * sd] != prev[2 * sd] or cnt[2 * sd + 1] != prev[2 * sd + 1]:
                side_last_move[sd] = now
        prev = list(cnt)
        dist = sum(abs(c - c0[i]) for i, c in enumerate(cnt)) / 4 * MPC
        if now - last_print >= 1000:
            ra = next(x for _, x in b.rows if x[0] >= now - 1000)
            dt = max(1e-3, (now - ra[0]) / 1000)
            v = [(cnt[i] - ra[20 + i]) * MPC / dt for i in range(4)]
            print("  %4.1f | %s |  %.2f" % ((now - t0) / 1000, " ".join("%.3f" % x for x in v), dist))
            last_print = now
        stalled = [now - side_last_move[sd] > 1000 for sd in (0, 1)]
        if any(stalled):
            why = "STALL (%s) - no count for 1 s" % " + ".join(n for n, s in zip(("left", "right"), stalled) if s)
            t_roll = (min(side_last_move) - t0) / 1000
            break
        if dist >= a.max_dist:
            why, t_roll = "max distance %.1f m (still rolling)" % a.max_dist, (now - t0) / 1000
            break
        if now - t0 >= a.max_s * 1000:
            why, t_roll = "max time %.0f s (still rolling)" % a.max_s, (now - t0) / 1000
            break
    b.key("x", "STOP")
    b.pump(1.0)
    cnt = b.rows[-1][1][20:24]
    dist = sum(abs(c - c0[i]) for i, c in enumerate(cnt)) / 4 * MPC
    avg = dist / t_roll if t_roll > 0 else 0
    print("  -> %s" % why)
    print("  RESULT %s PWM %d: rolled %.1f s, %.2f m after the kick, mean %.3f m/s" % (name, a.pwm, t_roll, dist, avg))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pwm", type=int, default=80)
    ap.add_argument("--kick", type=int, default=112)
    ap.add_argument("--kick-s", type=float, default=0.4)
    ap.add_argument("--max-dist", type=float, default=1.2)
    ap.add_argument("--max-s", type=float, default=40.0)
    ap.add_argument("--fwd-only", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    if a.dry:
        a.kick, a.pwm = 50, 40
    if a.pwm % 2 or a.kick % 2:
        sys.exit("PWM values must be even (firmware keys step by 2)")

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
        for d in (("w",) if a.fwd_only else ("w", "s")):
            h0 = b.rows[-1][1][28]
            hold_run(b, d, a)
            print("  heading change: %+.1f deg" % (b.rows[-1][1][28] - h0))
    except (RuntimeError, KeyboardInterrupt) as e:
        print("\n!!! %s  -> if the rover still moves: MOTOR SWITCH OFF !!!" % e)
        rc = 2
    finally:
        b.close()
        path = log_path("long_hold")
        with open(path, "w") as f:
            f.write("t," + ",".join("c%d" % i for i in range(31)) + "\n")
            for t, r in b.rows:
                f.write("%.3f,%s\n" % (t, ",".join("%g" % x for x in r)))
        print("log: %s" % path)
        print("ESP32 FAULT/WATCHDOG lines: %d" % len([m for _, m in b.msgs if "FAULT" in m or "WATCHDOG" in m]))
    sys.exit(rc)


if __name__ == "__main__":
    main()
