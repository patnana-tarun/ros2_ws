#!/usr/bin/env python3
"""FLOOR, CLOSED LOOP step test of the speed controller (kick start + PI firmware, 2026-12-12).

For each target speed (default 0.05 0.10 0.15 0.30 m/s): forward leg, stop, reverse leg, stop
-> the rover ends near its start. Leg time = min(--max-s, --leg-m / v) s (each leg <= 0.6 m).
Per leg: time to first motion (kick), settle time (side speed within +-10 % / 0.01 m/s and stays),
steady mean + sd per side over the 2nd half, PWM range, re-kicks, heading change.
PASS per leg: 0.4 s rolling mean settles < 0.5 s after motion, |error| < 10 % at <= 0.05 m/s and < 5 %
above, no stall, left within max(5 %, 0.005 m/s) of right. Speeds in the table are from encoder COUNTS. Bench keys in closed loop (debug CSV); gains with --kp/--ki (keys k/l/i/u).

Opening the port resets the ESP32: rover STILL ~25 s.
Usage: ./step_test.py [--speeds 0.05,0.10,0.15,0.30] [--kp 300] [--ki 600] [--fwd-only]
       ./step_test.py --dry      (motor switch OFF! checks the tool; the firmware will FAULT/re-kick)
"""
import argparse
import statistics as st
import sys
import time

from low_speed_ramp import Bench, MPC, log_path


def set_target(b, cur, want):
    while abs(cur - want) > 0.001:
        k, d = ("+", 0.025) if want > cur else ("-", -0.025)
        b.key(k, "Target speed: %.3f" % (cur + d))
        cur = round(cur + d, 3)
    return cur


def set_gain(b, cur, want, up, dn, step, label):
    while abs(cur - want) >= step / 2:
        k, d = (up, step) if want > cur else (dn, -step)
        b.key(k, "%s = %.0f" % (label, cur + d) if label == "Ki" else "%s = %.2f" % (label, cur + d))
        cur += d
    return cur


def leg(b, dkey, v, secs):
    i0 = len(b.rows)
    m0 = len(b.msgs)
    h0 = b.rows[-1][1][28]
    b.key(dkey, "BOTH SIDES")
    b.pump(secs)
    rows = [r for _, r in b.rows[i0:]]
    b.key("x", "STOP")
    b.pump(1.2)
    t0 = rows[0][0]
    tt = [(r[0] - t0) / 1000 for r in rows]
    cnt0 = rows[0][20:24]
    first = next((t for t, r in zip(tt, rows) if any(r[20 + i] != cnt0[i] for i in range(4))), None)
    res = {"first": first, "rekicks": sum(1 for _, m in b.msgs[m0:] if "re-kick" in m),
           "faults": [m for _, m in b.msgs[m0:] if "FAULT" in m], "head": rows[-1][28] - h0}
    tol = max(0.10 * v, 0.01)
    for side, col in (("L", 4), ("R", 5)):
        # 0.4 s rolling mean (10 rows at 25 Hz): one encoder count is a big step at 0.05 m/s
        raw = [abs(r[col]) for r in rows]
        sp = [sum(raw[max(0, k - 9):k + 1]) / len(raw[max(0, k - 9):k + 1]) for k in range(len(raw))]
        settle = None
        for k in range(len(sp)):
            if all(abs(x - v) <= tol for x in sp[k:]):
                settle = tt[k]
                break
        half = [r for t, r in zip(tt, rows) if t >= secs / 2]
        ks = (0, 1) if side == "L" else (2, 3)
        if len(half) > 3:
            dt = (half[-1][0] - half[0][0]) / 1000
            mean = sum(abs(half[-1][20 + i] - half[0][20 + i]) for i in ks) / 2 * MPC / dt
            sd = st.pstdev(abs(r[col]) for r in half)
        else:
            mean, sd = 0.0, 0.0
        pw = [abs(r[10 if side == "L" else 11]) for r in half] or [0]
        res[side] = {"settle": settle, "mean": mean, "sd": sd, "pwm": (min(pw), max(pw))}
    L, R = res["L"], res["R"]
    lim = 0.10 if v <= 0.051 else 0.05
    ok_set = all(s["settle"] is not None and first is not None and s["settle"] - first < 0.5 for s in (L, R))
    ok_err = all(abs(s["mean"] - v) / v < lim for s in (L, R))
    ok_lr = abs(L["mean"] - R["mean"]) < max(0.05 * v, 0.005)
    ok = ok_set and ok_err and ok_lr and not res["faults"] and res["rekicks"] == 0
    res["verdict"] = "PASS" if ok else "FAIL(" + ",".join(n for n, g in (
        ("settle", ok_set), ("error", ok_err), ("L/R", ok_lr), ("stall", not res["faults"] and res["rekicks"] == 0)) if not g) + ")"
    return res


def fmt(x, f="%.2f"):
    return "-" if x is None else f % x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speeds", default="0.05,0.10,0.15,0.30")
    ap.add_argument("--kp", type=float, default=None)
    ap.add_argument("--ki", type=float, default=None)
    ap.add_argument("--leg-m", type=float, default=0.6)
    ap.add_argument("--max-s", type=float, default=5.0)
    ap.add_argument("--fwd-only", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    speeds = [float(x) for x in a.speeds.split(",")]
    if a.dry:
        speeds, a.max_s = [0.05], 1.5

    b = Bench()
    rc, out = 0, []
    try:
        end = time.time() + 25
        while time.time() < end and len(b.rows) < 10:
            b.pump(0.2, keep=False)
        if len(b.rows) < 10:
            raise RuntimeError("no debug CSV from the ESP32 (main firmware? USB?)")
        print("ESP32 running, waiting for the gyro calibration ...")
        b.pump(3.0, keep=False)
        for _, m in b.msgs:
            if any(k in m for k in ("Kp", "reset reason", "gyro bias", "REJECTED")):
                print("  " + m[:110])
        if int(b.rows[-1][1][1]) != 0:
            b.key("o", "CLOSED-LOOP")
        kp = b.rows[-1][1][12]
        if a.kp is not None:
            kp = set_gain(b, kp, a.kp, "k", "l", 20.0, "Kp")
        if a.ki is not None:
            set_gain(b, 600.0, a.ki, "i", "u", 100.0, "Ki")      # firmware boots with Ki 600
        b.key("r", "reset")
        cur = 0.40
        print("\n  v    dir | motion s | settle L/R s | mean L / R m/s (2nd half) | sd L/R | PWM L / R      | re-kick | head  | result")
        for v in speeds:
            cur = set_target(b, cur, v)
            secs = min(a.max_s, a.leg_m / v)
            for d in (("w",) if a.fwd_only else ("w", "s")):
                r = leg(b, d, v, secs)
                out.append((v, d, r))
                L, R = r["L"], r["R"]
                print(" %.2f  %s  |   %s   |  %s / %s  |   %.3f / %.3f   (%+.0f%%/%+.0f%%) | %.3f/%.3f | %3d-%3d/%3d-%3d | %4d    | %+5.1f | %s" % (
                    v, "fwd" if d == "w" else "rev", fmt(r["first"]), fmt(L["settle"]), fmt(R["settle"]),
                    L["mean"], R["mean"], 100 * (L["mean"] - v) / v, 100 * (R["mean"] - v) / v,
                    L["sd"], R["sd"], *L["pwm"], *R["pwm"], r["rekicks"], r["head"], r["verdict"]))
                for f in r["faults"]:
                    print("        ESP32: " + f[:110])
                if r["faults"]:
                    raise RuntimeError("firmware FAULT - stopping the test")
        n_ok = sum(1 for *_, r in out if r["verdict"] == "PASS")
        print("\nSTEP TEST: %d / %d legs PASS" % (n_ok, len(out)))
    except (RuntimeError, KeyboardInterrupt) as e:
        print("\n!!! %s  -> if the rover still moves: MOTOR SWITCH OFF !!!" % e)
        rc = 2
    finally:
        b.close()
        path = log_path("step_test")
        with open(path, "w") as f:
            f.write("t," + ",".join("c%d" % i for i in range(31)) + "\n")
            for t, r in b.rows:
                f.write("%.3f,%s\n" % (t, ",".join("%g" % x for x in r)))
        print("log: %s" % path)
        print("ESP32 FAULT/WATCHDOG lines: %d" % len([m for _, m in b.msgs if "FAULT" in m or "WATCHDOG" in m]))
    sys.exit(rc)


if __name__ == "__main__":
    main()
