#!/usr/bin/env python3
"""Floor ramp (stage T0): find the open-loop PWM where each side starts rolling
and the PWM needed for 0.10 / 0.15 / 0.20 m/s, ON THE FLOOR.

Needs the main firmware (firmware/explorer_rover_esp32, debug-CSV mode, >= 26 columns).

Usage:
  floor_ramp.py LOGFILE [--start 60] [--step 2] [--dt 0.5] [--stop-speed 0.20] [--max-dist 1.2] [--max-pwm 191]

Sequence: open-loop FORWARD ramp until both sides >= stop-speed (or max-dist / PWM max),
stop, pause, then the same ramp in REVERSE (brings the rover back), stop, back to closed loop.
Safety: if no CSV row arrives for 1 s it prints FREEZE and exits -> CUT THE MOTOR BATTERY.
Every line is logged with the laptop clock, like rover_serial.py.
"""
import argparse
import sys
import time

import serial

PORT, BAUD = "/dev/ttyUSB0", 115200
M_PER_COUNT = 3.14159265 * 0.0657 / 40.0
NAMES = ["LF", "LR", "RF", "RR"]


class Rover:
    def __init__(self, logpath):
        self.ser = serial.Serial(PORT, BAUD, timeout=0.02)
        self.buf = b""
        self.log = open(logpath, "w")
        self.rows = []          # parsed CSV rows: (laptop_t, fields as floats)
        self.msgs = []          # '#' lines from the ESP32 (key acknowledgements)
        self.last_row_t = time.time()
        self.t0 = time.time()

    def send(self, keys):
        self.ser.write(keys.encode())

    def pump(self, dur):
        end = time.time() + dur
        while time.time() < end:
            data = self.ser.read(4096)
            if data:
                self.buf += data
                while b"\n" in self.buf:
                    line, self.buf = self.buf.split(b"\n", 1)
                    s = line.decode(errors="replace").rstrip("\r")
                    now = time.time()
                    self.log.write(time.strftime("%H:%M:%S", time.localtime(now))
                                   + f".{int((now % 1) * 10)},{s}\n")
                    f = s.split(",")
                    if len(f) >= 26 and f[0].isdigit():
                        try:
                            self.rows.append((now, [float(x) for x in f]))
                            self.last_row_t = now
                        except ValueError:
                            pass
                    elif s.startswith("#"):
                        self.msgs.append(s)
                    if (s.startswith("#") and "Open-loop PWM" not in s) or s.startswith("WATCHDOG"):
                        print(f"[{now - self.t0:6.1f}] {s}")
            if time.time() - self.last_row_t > 1.0:
                raise RuntimeError("FREEZE: no CSV row for 1 s")

    def expect_ack(self, keys, text, wait=0.6):
        """Send keys and require an ESP32 '#' line containing text, else abort.
        Catches a dead ESP32 serial RX (seen 2026-12-07 15:27) before anything moves."""
        n = len(self.msgs)
        self.send(keys)
        end = time.time() + wait
        while time.time() < end:
            self.pump(0.05)
            if any(text in m for m in self.msgs[n:]):
                return
        raise RuntimeError(f"NO ACK from ESP32 for '{keys}' (expected '{text}') - serial RX dead?")

    def latest(self):
        return self.rows[-1][1] if self.rows else None

    def close(self):
        try:
            self.ser.write(b"x")
        finally:
            self.log.close()
            self.ser.close()


def set_mode(rv, want_open):
    for _ in range(3):
        rv.pump(0.3)
        r = rv.latest()
        if r is None:
            raise RuntimeError("no CSV rows - is the main firmware flashed?")
        if int(r[1]) == (1 if want_open else 0):
            return
        rv.send("o")
        rv.pump(0.3)
    raise RuntimeError("could not switch mode")


def ramp(rv, key, a):
    """One open-loop ramp in direction key ('w' or 's'). Returns list of steps."""
    rv.expect_ack("x", "STOP")             # stop
    rv.expect_ack("0", "Open-loop PWM = 0")
    rv.pump(1.0)
    rv.expect_ack(key, "BOTH SIDES")       # direction
    pwm = 0
    while pwm + 10 <= a.start:             # jump to start PWM with '>' (+10)
        rv.send(">"); pwm += 10
    while pwm < a.start:
        rv.send("."); pwm += 2
    rv.pump(0.3)
    c0 = rv.latest()[20:24]
    steps, fast_steps = [], 0
    while True:
        i0 = len(rv.rows)
        rv.pump(a.dt)
        seg = [r for _, r in rv.rows[i0:]]
        if not seg:
            continue
        cmd = abs(int(seg[-1][24]))
        mL = sum(abs(r[4]) for r in seg) / len(seg)
        mR = sum(abs(r[5]) for r in seg) / len(seg)
        cnt = seg[-1][20:24]
        dist = max(c - c0[i] for i, c in enumerate(cnt)) * M_PER_COUNT
        steps.append({"pwm": cmd, "mL": mL, "mR": mR, "cnt": cnt,
                      "wheel": [sum(abs(r[6 + i]) for r in seg) / len(seg) for i in range(4)]})
        print(f"  {key} pwm {cmd:3d}  L {mL:.3f}  R {mR:.3f} m/s  dist {dist:.2f} m")
        fast_steps = fast_steps + 1 if (mL >= a.stop_speed and mR >= a.stop_speed) else 0
        if fast_steps >= 1:
            why = f"both sides >= {a.stop_speed} m/s"
            break
        if dist >= a.max_dist:
            why = f"max distance {a.max_dist} m"
            break
        if cmd >= min(191, a.max_pwm):
            why = f"PWM max {cmd}"
            break
        if len(steps) >= 3 and cmd >= 120 and steps[-1]["cnt"] == steps[-3]["cnt"]:
            raise RuntimeError("encoder counts frozen at PWM >= 120 - poll timer stalled?")
        if len(steps) >= 3 and steps[-1]["pwm"] == steps[-3]["pwm"] and cmd < min(191, a.max_pwm):
            raise RuntimeError("PWM not following the keys - serial RX dead?")
        rv.send("." * max(1, a.step // 2))
    rv.send("x")
    print(f"  -> stopped: {why}")
    rv.pump(2.0)
    return steps


def analyse(name, steps):
    print(f"\n=== {name} ===")
    # start PWM per wheel: first step after which the wheel's count rises in every later step
    for i, n in enumerate(NAMES):
        start = None
        for k in range(1, len(steps)):
            if all(steps[j]["cnt"][i] > steps[j - 1]["cnt"][i] for j in range(k, len(steps))):
                start = steps[k]["pwm"]
                break
        print(f"  {n}: starts rolling at PWM {start}")
    for side, key in (("LEFT", "mL"), ("RIGHT", "mR")):
        out = []
        for v in (0.02, 0.10, 0.15, 0.20):
            p = next((s["pwm"] for s in steps if s[key] >= v), None)
            out.append(f"{v:.2f}->{p}")
        print(f"  {side}: PWM for speed  " + "  ".join(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--start", type=int, default=60)
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--dt", type=float, default=0.5)
    ap.add_argument("--stop-speed", type=float, default=0.20)
    ap.add_argument("--max-dist", type=float, default=1.2)
    ap.add_argument("--max-pwm", type=int, default=191)
    a = ap.parse_args()

    rv = Rover(a.log)
    try:
        rv.pump(0.5)
        set_mode(rv, True)
        rv.expect_ack("r", "reset")
        print("FORWARD ramp")
        fwd = ramp(rv, "w", a)
        print("REVERSE ramp")
        rev = ramp(rv, "s", a)
        set_mode(rv, False)
        analyse("FORWARD", fwd)
        analyse("REVERSE", rev)
    except RuntimeError as e:
        print(f"\n!!! {e}  -> CUT THE MOTOR BATTERY if the rover is still moving !!!")
        sys.exit(2)
    finally:
        rv.close()
        print(f"log: {a.log}")


if __name__ == "__main__":
    main()
