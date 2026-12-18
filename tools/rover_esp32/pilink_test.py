#!/usr/bin/env python3
"""Step 6 Pi-link test: acts like the Pi bridge (S lines with checksum at 20 Hz) and checks
the ESP32's T telemetry. Firmware: src/explorer_bringup/firmware/explorer_rover_esp32.

Usage:
  pilink_test.py LOG bench            wheels LIFTED: telemetry rate/checksums, drive, watchdog,
                                       bad checksum, back to debug CSV (D)
  pilink_test.py LOG turn [--secs 25] motor power OFF: integrates gz while you turn 90 deg by hand
  pilink_test.py LOG drive [--dist 1.0] [--speed 0.30]
                                       on the FLOOR: drives until mean travel >= dist, then compare tape
Every received line is logged with the laptop clock.
"""
import argparse
import math
import sys
import time

import serial

PORT, BAUD = "/dev/ttyUSB0", 115200


def xor(text):
    c = 0
    for ch in text.encode():
        c ^= ch
    return c


def framed(text):
    return f"{text}*{xor(text):02X}\n".encode()


class Link:
    def __init__(self, log):
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = PORT, BAUD, 0
        self.ser.dtr = self.ser.rts = False          # do not reset the ESP32
        self.ser.open()
        self.log = open(log, "w")
        self.buf = b""
        self.t_lines = []     # (laptop_t, fields list as str, valid)
        self.bad = 0
        self.msgs = []        # (laptop_t, text)
        self.csv_rows = 0

    def send(self, text):
        self.ser.write(framed(text))

    def send_raw(self, raw):
        self.ser.write(raw)

    def pump(self, dur):
        end = time.time() + dur
        while True:
            data = self.ser.read(4096)
            if data:
                self.buf += data
                *lines, self.buf = self.buf.split(b"\n")
                for raw in lines:
                    s = raw.decode(errors="replace").strip()
                    now = time.time()
                    self.log.write(time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 100):02d},{s}\n")
                    if s.startswith("#"):
                        self.msgs.append((now, s))
                        print(f"   ESP32 {s}")
                    elif s.startswith("T,"):
                        body, star, cs = s.partition("*")
                        ok = bool(star) and cs[:2].upper() == f"{xor(body):02X}"
                        f = body.split(",")
                        if ok and len(f) == 15:
                            self.t_lines.append((now, f))
                        else:
                            self.bad += 1
                    elif s[:1].isdigit() and s.count(",") >= 25:
                        self.csv_rows += 1
            if time.time() >= end:
                return
            time.sleep(0.002)

    def run_s(self, left, right, secs, rate=20.0):
        """Send S lines at `rate` for `secs`."""
        end = time.time() + secs
        while time.time() < end:
            self.send(f"S,{left:.3f},{right:.3f}")
            self.pump(1.0 / rate)

    def close(self):
        try:
            self.send("S,0,0")
            time.sleep(0.05)
        finally:
            self.log.close()
            self.ser.close()


def tl(f):
    """Parse a T field list into a dict."""
    return {"ms": int(f[1]), "um": [int(x) for x in f[2:6]], "g": [float(x) for x in f[6:9]],
            "a": [float(x) for x in f[9:12]], "pwm": (int(f[12]), int(f[13])), "flags": int(f[14])}


def verdict(ok, text):
    print(f"  [{'PASS' if ok else 'FAIL'}] {text}")
    return ok


def bench(lk):
    results = []
    print("\n1) TELEMETRY: S,0,0 at 20 Hz for 4 s")
    lk.run_s(0, 0, 1.0)                    # first S switches to T mode
    n0, b0, t0 = len(lk.t_lines), lk.bad, time.time()
    lk.run_s(0, 0, 3.0)
    n, bad, dur = len(lk.t_lines) - n0, lk.bad - b0, time.time() - t0
    rate = n / dur
    print(f"   {n} valid T lines, {bad} bad, {rate:.1f} Hz")
    results.append(verdict(rate > 45 and bad == 0, f"~50 Hz T lines ({rate:.1f} Hz), 100 % valid checksums ({bad} bad)"))
    if n:
        t = tl(lk.t_lines[-1][1])
        print(f"   last: flags {t['flags']} (1 IMU, 2 drive, 4 watchdog), accel {t['a']}, gyro {t['g']}")
        results.append(verdict(t["flags"] & 3 == 3, "flags show IMU ok + drive enabled"))

    print("\n2) DRIVE: S,0.300,0.300 for 3 s (wheels lifted!)")
    u0 = tl(lk.t_lines[-1][1])["um"]
    lk.run_s(0.30, 0.30, 3.0)
    t = tl(lk.t_lines[-1][1])
    d = [b - a for a, b in zip(u0, t["um"])]
    print(f"   travel LF LR RF RR (um): {d}, PWM {t['pwm']}")
    results.append(verdict(all(x > 100000 for x in d) and t["pwm"][0] > 0 and t["pwm"][1] > 0,
                           "all 4 wheels travelled forward, PWM > 0"))

    print("\n3) WATCHDOG: stop sending for 1.5 s")
    t_last = time.time()
    lk.pump(1.5)
    after = [(now - t_last, tl(f)) for now, f in lk.t_lines if now > t_last]
    t_flag = next((dt for dt, x in after if x["flags"] & 4), None)
    t_zero = next((dt for dt, x in after if x["pwm"] == (0, 0)), None)
    print(f"   watchdog flag after {t_flag if t_flag is None else round(t_flag, 3)} s, PWM 0 after "
          f"{t_zero if t_zero is None else round(t_zero, 3)} s")
    results.append(verdict(t_flag is not None and t_flag <= 0.6, "watchdog flag 4 within ~0.55 s"))
    results.append(verdict(t_zero is not None and t_zero <= 0.95, "PWM 0 within ~0.9 s (0.5 s + soft stop)"))

    print("\n4) BAD CHECKSUM: S,0.300,0.300*00 for 1 s")
    m0 = len(lk.msgs)
    u0 = tl(lk.t_lines[-1][1])["um"]
    end = time.time() + 1.0
    while time.time() < end:
        lk.send_raw(b"S,0.300,0.300*00\n")
        lk.pump(0.05)
    t = tl(lk.t_lines[-1][1])
    errs = sum(1 for _, m in lk.msgs[m0:] if "ERR checksum" in m)
    moved = max(abs(b - a) for a, b in zip(u0, t["um"]))
    print(f"   '# ERR checksum' x{errs}, PWM {t['pwm']}, max travel change {moved} um")
    results.append(verdict(errs > 0 and t["pwm"] == (0, 0) and moved < 20000, "bad lines rejected, wheels did not move"))

    print("\n6) BACK TO DEBUG CSV: key D")
    c0 = lk.csv_rows
    lk.send_raw(b"D")
    lk.pump(1.5)
    rows = lk.csv_rows - c0
    print(f"   {rows} debug CSV rows in 1.5 s")
    results.append(verdict(rows > 20, "debug CSV back (~25 rows/s)"))
    print(f"\nBENCH: {sum(results)}/{len(results)} checks passed")


def turn(lk, secs):
    print(f"motor power OFF. Integrating gz for {secs:.0f} s: TURN THE ROVER 90 deg LEFT by hand, hold.")
    lk.run_s(0, 0, 0.5)
    i0 = len(lk.t_lines)
    lk.run_s(0, 0, secs)
    rows = [tl(f) for _, f in lk.t_lines[i0:]]
    ang = 0.0
    for a, b in zip(rows, rows[1:]):
        ang += b["g"][2] * (b["ms"] - a["ms"]) / 1000.0
    print(f"\nintegrated gz = {ang:+.4f} rad = {math.degrees(ang):+.2f} deg   (90 deg = 1.5708 rad)")
    verdict(abs(abs(ang) - math.pi / 2) <= 0.03 * math.pi / 2, "90 deg turn reads 1.571 rad +-3 %")


def drive(lk, dist, speed):
    print(f"FLOOR test: driving at {speed:.2f} m/s until mean travel >= {dist:.2f} m")
    lk.run_s(0, 0, 1.0)
    u0 = tl(lk.t_lines[-1][1])["um"]
    t0 = time.time()
    while time.time() - t0 < 10:
        lk.run_s(speed, speed, 0.1)
        u = tl(lk.t_lines[-1][1])["um"]
        if sum(b - a for a, b in zip(u0, u)) / 4 >= dist * 1e6:
            break
    lk.run_s(0, 0, 2.0)
    u = tl(lk.t_lines[-1][1])["um"]
    d = [b - a for a, b in zip(u0, u)]
    print(f"\ntravel LF LR RF RR (um): {d}   mean {sum(d) / 4 / 1e6:.3f} m")
    print("Measure the real distance with the tape: pass when it matches the mean within 2 %.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("mode", choices=["bench", "turn", "drive"])
    ap.add_argument("--secs", type=float, default=25.0)
    ap.add_argument("--dist", type=float, default=1.0)
    ap.add_argument("--speed", type=float, default=0.30)
    a = ap.parse_args()
    lk = Link(a.log)
    try:
        lk.pump(0.3)
        {"bench": lambda: bench(lk), "turn": lambda: turn(lk, a.secs),
         "drive": lambda: drive(lk, a.dist, a.speed)}[a.mode]()
    except KeyboardInterrupt:
        print("\ninterrupted")
    finally:
        lk.close()
        print(f"log: {a.log}")


if __name__ == "__main__":
    sys.exit(main())
