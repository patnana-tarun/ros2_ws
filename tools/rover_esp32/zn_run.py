#!/usr/bin/env python3
"""ZN P-only trial (stage T2) on the floor, main firmware closed-loop mode.

Usage:
  zn_run.py LOGFILE --kp 200 [--target 0.30] [--secs 4]

One trial: set Kp exactly, set target speed, reset counts,
FORWARD `secs` (keep-alive every 0.3 s), stop 2 s, REVERSE `secs` (brings the rover back), stop.
Then prints, for the last 2.5 s of each direction and each side:
mean speed, swing (sd and min..max), swing period, and how often the PWM sat on the 100 clamp.
Safety: aborts on a missing key ack, no CSV for 1 s, or any '# FAULT' from the firmware.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from floor_ramp import Rover, set_mode  # noqa: E402

ANALYSE_S = 2.5
MIN_RUN_PWM = 85


def check_fault(rv, n0):
    for m in rv.msgs[n0:]:
        if "FAULT" in m:
            raise RuntimeError(m)


def set_target(rv, target):
    for _ in range(16):                       # down to the 0.05 minimum
        rv.expect_ack("-", "Target speed")
    steps = round((target - 0.05) / 0.025)
    for _ in range(steps):
        rv.expect_ack("+", "Target speed")
    last = rv.msgs[-1]
    if f"{target:.3f}" not in last:
        raise RuntimeError(f"target not set: {last}")


def set_kp(rv, kp):
    if kp % 20:
        raise RuntimeError("Kp must be a multiple of 20")
    for _ in range(30):                       # to 0 (L = -100)
        rv.expect_ack("L", "Kp =")
    for _ in range(kp // 100):
        rv.expect_ack("K", "Kp =")
    for _ in range((kp % 100) // 20):
        rv.expect_ack("k", "Kp =")
    if f"Kp = {kp:.2f}" not in rv.msgs[-1]:
        raise RuntimeError(f"Kp not set: {rv.msgs[-1]}")


def run_dir(rv, key, secs, n0):
    rv.expect_ack(key, "BOTH SIDES")
    t_start = time.time()
    c0 = rv.latest()[20:24]
    while time.time() - t_start < secs:
        rv.send(" ")
        rv.pump(0.3)
        check_fault(rv, n0)
        if time.time() - t_start > 1.0 and rv.latest()[20:24] == c0:
            rv.send("x")
            raise RuntimeError("no encoder counts at all after 1 s of driving - motor power off or encoders dead?")
        if time.time() - t_start > 1.5:       # dead-encoder check (LF/LR, RF/RR pairs)
            d = [c - c0[i] for i, c in enumerate(rv.latest()[20:24])]
            for a_, b_, na, nb in ((0, 1, "LF", "LR"), (2, 3, "RF", "RR")):
                if (d[a_] == 0 and d[b_] > 20) or (d[b_] == 0 and d[a_] > 20):
                    rv.send("x")
                    raise RuntimeError(f"encoder dead on one wheel: {na} {d[a_]} vs {nb} {d[b_]} counts")
                if max(d[a_], d[b_]) > 30 and min(d[a_], d[b_]) < 0.7 * max(d[a_], d[b_]):
                    rv.send("x")
                    raise RuntimeError(f"encoder missing counts: {na} {d[a_]} vs {nb} {d[b_]} (< 70 %)")
    t_end = time.time()
    rv.expect_ack("x", "STOP")
    rv.pump(2.0)
    check_fault(rv, n0)
    return t_start, t_end


def period_s(t, v):
    """Mean swing period from upward mean-crossings with a small hysteresis."""
    if len(v) < 10:
        return None
    m = sum(v) / len(v)
    sd = (sum((x - m) ** 2 for x in v) / len(v)) ** 0.5
    h = max(0.3 * sd, 0.003)
    ups, state = [], 0
    for ti, x in zip(t, v):
        if state <= 0 and x > m + h:
            ups.append(ti)
            state = 1
        elif state >= 0 and x < m - h:
            state = -1
    if len(ups) < 3:
        return None
    return (ups[-1] - ups[0]) / (len(ups) - 1)


def analyse(rv, name, t_start, t_end):
    seg = [(ts, r) for ts, r in rv.rows if t_end - ANALYSE_S <= ts <= t_end]
    if not seg:
        print(f"  {name}: no data")
        return
    esp_t = [r[0] / 1000.0 for _, r in seg]
    print(f"  {name} (last {ANALYSE_S} s, {len(seg)} rows):")
    for side, ci, pi in (("LEFT ", 4, 10), ("RIGHT", 5, 11)):
        v = [abs(r[ci]) for _, r in seg]
        p = [abs(int(r[pi])) for _, r in seg]
        m = sum(v) / len(v)
        sd = (sum((x - m) ** 2 for x in v) / len(v)) ** 0.5
        per = period_s(esp_t, v)
        clamp = 100.0 * sum(1 for x in p if x <= MIN_RUN_PWM) / len(p)
        print(f"    {side} speed {m:.3f} m/s  swing sd {sd:.3f}  range {min(v):.3f}..{max(v):.3f}"
              f"  period {('%.2f s' % per) if per else '-'}"
              f"  | PWM {min(p)}..{max(p)} (mean {sum(p)/len(p):.0f}), at clamp {clamp:.0f}%")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--kp", type=int, required=True)
    ap.add_argument("--target", type=float, default=0.30)
    ap.add_argument("--secs", type=float, default=4.0)
    a = ap.parse_args()

    rv = Rover(a.log)
    try:
        rv.pump(0.5)
        set_mode(rv, False)                   # closed loop
        rv.expect_ack("x", "STOP")
        set_target(rv, a.target)
        set_kp(rv, a.kp)
        rv.expect_ack("r", "reset")
        n0 = len(rv.msgs)
        print(f"Kp {a.kp}, target {a.target:.2f} m/s: FORWARD {a.secs:.0f} s")
        f0, f1 = run_dir(rv, "w", a.secs, n0)
        print(f"REVERSE {a.secs:.0f} s")
        r0, r1 = run_dir(rv, "s", a.secs, n0)
        print(f"\n=== Kp {a.kp} ===")
        analyse(rv, "FORWARD", f0, f1)
        analyse(rv, "REVERSE", r0, r1)
    except RuntimeError as e:
        print(f"\n!!! {e}  -> CUT THE MOTOR POWER if the rover is still moving !!!")
        sys.exit(2)
    finally:
        rv.close()
        print(f"log: {a.log}")


if __name__ == "__main__":
    main()
