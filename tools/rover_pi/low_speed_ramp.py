#!/usr/bin/env python3
"""FLOOR, open loop: how slowly can the rover roll?  (low-speed test, step 1 of speed tuning)

For each direction (forward, then reverse = drives back):
  UP   : PWM from --start, +2 every --up-dt s until BOTH sides roll at >= --roll m/s
  DOWN : then -2 every --down-dt s until BOTH sides stop (no encoder count in a step)
UP gives the START PWM (static friction), DOWN the lowest PWM that KEEPS it rolling and the
slowest steady speed. The gap between them is the stick-slip problem.

Raw serial, no ROS, bench keys of the main firmware (explorer_rover_esp32, debug CSV mode).
Opening the port on the Pi resets the ESP32: rover STILL ~5 s (gyro calibration).
Safety: max distance per direction, PWM cap, ack check on every key, no CSV for 1 s = abort.

Usage: ./low_speed_ramp.py [--start 80] [--max-pwm 150] [--max-dist 1.2] [--fwd-only]
       ./low_speed_ramp.py --dry          (PWM capped at 60: wheels do not turn; checks the tool)
"""
import argparse
import statistics as st
import sys
import time

import serial
from rover_link import PORT, log_path

MPC = 3.14159265 * 0.0657 / 40.0          # metres per encoder count (effective wheel 65.7 mm)
NAMES = ["LF", "LR", "RF", "RR"]


class Bench:
    def __init__(self):
        self.s = serial.Serial()
        self.s.port, self.s.baudrate, self.s.timeout = PORT, 115200, 0
        self.s.dtr = self.s.rts = False
        self.s.open()
        self.t0 = time.time()
        self.buf = b""
        self.rows = []          # (t, [31 floats])
        self.msgs = []          # (t, '# ...')
        self.raw = open(log_path("low_speed_raw", "txt"), "w")
        self.last_row = time.time()
        self.next_keep = 0.0

    def pump(self, secs, keep=True):
        end = time.time() + secs
        while time.time() < end:
            if keep and time.time() > self.next_keep:
                self.s.write(b" ")                      # keep-alive (1 s bench watchdog)
                self.next_keep = time.time() + 0.3
            self.buf += self.s.read(4096)
            *ls, self.buf = self.buf.split(b"\n")
            for l in ls:
                l = l.decode(errors="replace").strip()
                now = time.time() - self.t0
                self.raw.write("%.3f %s\n" % (now, l))
                if l.startswith("#"):
                    self.msgs.append((now, l))
                    if any(k in l for k in ("FAULT", "WATCHDOG", "stall")):
                        print("  ESP32: %s" % l[:110])
                    continue
                p = l.split(",")
                if len(p) == 31 and p[0].isdigit():
                    try:
                        self.rows.append((now, [float(x) for x in p]))
                        self.last_row = time.time()
                    except ValueError:
                        pass
            if self.rows and time.time() - self.last_row > 1.0:
                raise RuntimeError("FREEZE: no CSV row for 1 s")
            time.sleep(0.005)

    def key(self, k, ack, wait=0.8):
        n = len(self.msgs)
        self.s.write(k.encode())
        end = time.time() + wait
        while time.time() < end:
            self.pump(0.05)
            if any(ack in m for _, m in self.msgs[n:]):
                return
        raise RuntimeError("NO ACK for key '%s' (wanted '%s') - serial RX dead?" % (k, ack))

    def set_pwm(self, cur, want):
        while cur != want:
            if want - cur >= 10: k, d = ">", 10
            elif cur - want >= 10: k, d = "<", -10
            elif want > cur: k, d = ".", 2
            else: k, d = ",", -2
            self.key(k, "Open-loop PWM = %d" % (cur + d))
            cur += d
        return cur

    def stop(self):
        try:
            for _ in range(3):
                self.s.write(b"x")
                time.sleep(0.05)
            self.pump(0.6, keep=False)
            self.s.write(b"o")                          # back to closed loop (motors stop on toggle)
            self.pump(0.4, keep=False)
            self.s.write(b"x")
        except Exception:
            pass

    def close(self):
        self.stop()
        self.raw.close()
        self.s.close()


def step(b, pwm, secs):
    """Hold PWM for secs; return per-wheel speed from counts (skip the first 30 % = settling)."""
    i0 = len(b.rows)
    b.pump(secs)
    seg = b.rows[i0:]
    if len(seg) < 4:
        raise RuntimeError("no CSV rows during a step")
    k0 = int(len(seg) * 0.3)
    (ta, ra), (tb, rb) = seg[k0], seg[-1]
    dt = max(1e-3, (rb[0] - ra[0]) / 1000.0)            # ESP32 ms clock
    v = [(rb[20 + i] - ra[20 + i]) * MPC / dt for i in range(4)]
    moved = [rb[20 + i] - seg[0][1][20 + i] for i in range(4)]
    applied = int(abs(rb[10]))
    return {"pwm": pwm, "applied": applied, "v": v, "L": (v[0] + v[1]) / 2, "R": (v[2] + v[3]) / 2,
            "moved": moved, "cnt": rb[20:24], "head": rb[28]}


def ramp(b, dkey, a):
    dname = "FORWARD" if dkey == "w" else "REVERSE"
    b.key("x", "STOP")
    b.key("0", "Open-loop PWM = 0")
    b.pump(0.8)
    b.key(dkey, "BOTH SIDES")
    c0 = b.rows[-1][1][20:24]
    pwm = b.set_pwm(0, a.start)
    up, down, why = [], [], ""
    print("\n%s  UP (+2 / %.1f s)   PWM |  LF    LR    RF    RR  m/s |  L     R   | dist" % (dname, a.up_dt))

    def dist(s):
        return max(abs(c - c0[i]) for i, c in enumerate(s["cnt"])) * MPC

    while True:
        s = step(b, pwm, a.up_dt)
        up.append(s)
        print("                     %3d | %s | %.3f %.3f | %.2f m" % (
            pwm, " ".join("%.3f" % x for x in s["v"]), s["L"], s["R"], dist(s)))
        if s["L"] >= a.roll and s["R"] >= a.roll:
            why = "both sides >= %.2f m/s" % a.roll
            break
        if dist(s) >= a.max_dist / 2:
            why = "half max distance on the way up"
            break
        if pwm >= a.max_pwm:
            why = "PWM cap %d" % a.max_pwm
            break
        pwm = b.set_pwm(pwm, pwm + 2)
    print("  -> top: %s" % why)
    # Start the way down at the start PWM (it rolls there), not at the top: saves distance.
    k = len(up)
    while k > 0 and up[k - 1]["L"] > 0.03 and up[k - 1]["R"] > 0.03:
        k -= 1
    if k < len(up) and up[k]["pwm"] < pwm:
        pwm = b.set_pwm(pwm, up[k]["pwm"])
        print("  -> jump down to the start PWM %d" % pwm)
    print("%s  DOWN (-2 / %.1f s) PWM |  LF    LR    RF    RR  m/s |  L     R   | dist" % (dname, a.down_dt))
    while pwm > 0:
        pwm = b.set_pwm(pwm, max(0, pwm - 2))
        s = step(b, pwm, a.down_dt)
        down.append(s)
        print("                     %3d | %s | %.3f %.3f | %.2f m" % (
            pwm, " ".join("%.3f" % x for x in s["v"]), s["L"], s["R"], dist(s)))
        stopped = [all(s["moved"][i] == 0 for i in (0, 1)), all(s["moved"][i] == 0 for i in (2, 3))]
        if all(stopped):
            print("  -> both sides stopped")
            break
        if dist(s) >= a.max_dist:
            print("  -> max distance %.1f m" % a.max_dist)
            break
        if pwm <= a.floor_pwm:
            print("  -> PWM floor %d" % a.floor_pwm)
            break
    b.key("x", "STOP")
    b.pump(1.5)
    return up, down


def summary(name, up, down, roll):
    print("\n=== %s ===" % name)
    print("side  | start PWM (up) | last rolling PWM (down) | slowest steady speed (down) | PWM for 0.05 / 0.10 / 0.15 (down)")
    for side, ks in (("LEFT", (0, 1)), ("RIGHT", (2, 3))):
        # start = first PWM from which BOTH wheels of the side keep counting in every later UP step
        start = next((up[k]["pwm"] for k in range(len(up))
                      if all(all(up[j]["v"][i] > 0.01 for i in ks) for j in range(k, len(up)))), None)
        rolling = [s for s in down if all(s["moved"][i] > 0 for i in ks)]
        last = rolling[-1]["pwm"] if rolling else None
        slow = min((s[side[0]] for s in rolling), default=None)
        pw = []
        for v in (0.05, 0.10, 0.15):
            c = [s["pwm"] for s in rolling if s[side[0]] >= v]
            pw.append(str(min(c)) if c else "-")
        print("%-5s | %14s | %23s | %27s | %s" % (side, start, last,
              "%.3f m/s" % slow if slow is not None else "-", " / ".join(pw)))
    if up and down:
        print("heading change over the run: %+.1f deg (pivoting = sides unequal)" % (down[-1]["head"] - up[0]["head"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=80)
    ap.add_argument("--max-pwm", type=int, default=150)
    ap.add_argument("--roll", type=float, default=0.15, help="m/s both sides = top of the UP ramp")
    ap.add_argument("--up-dt", type=float, default=0.5)
    ap.add_argument("--down-dt", type=float, default=0.8)
    ap.add_argument("--floor-pwm", type=int, default=50)
    ap.add_argument("--max-dist", type=float, default=1.3, help="m per direction (abort)")
    ap.add_argument("--fwd-only", action="store_true")
    ap.add_argument("--dry", action="store_true", help="PWM <= 60: nothing turns, checks the tool")
    a = ap.parse_args()
    if a.dry:
        a.start, a.max_pwm, a.floor_pwm, a.up_dt, a.down_dt = 50, 60, 54, 0.4, 0.4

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
        for _, m in b.msgs:
            if "gyro" in m.lower():
                print("  " + m[:100])
        if int(b.rows[-1][1][1]) != 1:
            b.key("o", "OPEN-LOOP")
        b.key("r", "reset")
        res = [("FORWARD", ramp(b, "w", a))]
        if not a.fwd_only:
            res.append(("REVERSE", ramp(b, "s", a)))
        for name, (up, down) in res:
            summary(name, up, down, a.roll)
    except (RuntimeError, KeyboardInterrupt) as e:
        print("\n!!! %s  -> if the rover still moves: MOTOR SWITCH OFF !!!" % e)
        rc = 2
    finally:
        b.close()
        path = log_path("low_speed")
        with open(path, "w") as f:
            f.write("t," + ",".join("c%d" % i for i in range(31)) + "\n")
            for t, r in b.rows:
                f.write("%.3f,%s\n" % (t, ",".join("%g" % x for x in r)))
        print("log: %s (raw: logs/low_speed_raw_*.txt)" % path)
        faults = [m for _, m in b.msgs if "FAULT" in m or "WATCHDOG" in m]
        print("ESP32 FAULT/WATCHDOG lines: %d" % len(faults))
    sys.exit(rc)


if __name__ == "__main__":
    main()
