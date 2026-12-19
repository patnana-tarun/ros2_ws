"""Shared helper for the raw-serial rover tests on the Pi (no ROS).

Talks to the ESP32 main firmware (explorer_rover_esp32) over USB:
  Pi -> ESP32 : S,<left m/s>,<right m/s>*HH   (closed-loop side speeds, 0.5 s watchdog)
  ESP32 -> Pi : T,<ms>,<LF>,<LR>,<RF>,<RR>,<gx>,<gy>,<gz>,<ax>,<ay>,<az>,<pwmL>,<pwmR>,<flags>*HH  (50 Hz)
               wheel travel in micrometres (signed totals), gyro rad/s, accel m/s^2
Opening the port on the Pi resets the ESP32 (it boots + calibrates the gyro in ~3.5 s).
"""
import os
import sys
import time
from collections import Counter

import serial

# ESP32 = blue USB 3 top socket (by-path: by-id collides with the X2 adapter, both CP2102 serial 0001)
PORT = os.environ.get("ESP_PORT",
                      "/dev/serial/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.1:1.0-port0")
BAUD = 115200
T_LOSS = 0.3      # s without a valid T line while running -> stop + abort (safety net)
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")
WHEELS = ["LF", "LR", "RF", "RR"]


def framed(text):
    c = 0
    for ch in text.encode():
        c ^= ch
    return ("%s*%02X\n" % (text, c)).encode()


def log_path(name, ext="csv"):
    os.makedirs(LOG_DIR, exist_ok=True)
    return os.path.join(LOG_DIR, "%s_%s.%s" % (name, time.strftime("%Y%m%d_%H%M%S"), ext))


class Link:
    """Open the port, keep sending S lines, collect T lines and '#' messages."""

    def __init__(self, port=PORT):
        if not os.path.exists(port):
            sys.exit("ABORT: ESP32 not found at %s (USB unplugged or not powered)" % port)
        self.s = serial.Serial()
        self.s.port, self.s.baudrate, self.s.timeout = port, BAUD, 0
        self.s.dtr = self.s.rts = False
        self.s.open()
        self.t0 = time.time()
        self.buf = b""
        self.T = []      # (t, [fields...]) valid T lines
        self.msgs = []   # (t, text) '#' lines

    def now(self):
        return time.time() - self.t0

    def pump(self, cmd, secs, until_telemetry=False):
        end = time.time() + secs
        while time.time() < end:
            if until_telemetry and self.T:
                return True
            self.s.write(framed(cmd))
            t1 = time.time() + 0.05          # 20 Hz commands, like the bridge
            while time.time() < t1:
                self.buf += self.s.read(4096)
                *lines, self.buf = self.buf.split(b"\n")
                for raw in lines:
                    line = raw.decode(errors="replace").strip()
                    if line.startswith("#"):
                        self.msgs.append((round(self.now(), 2), line))
                    elif line.startswith("T,"):
                        body, _, cs = line.partition("*")
                        c = 0
                        for ch in body.encode():
                            c ^= ch
                        if cs[:2] == "%02X" % c:
                            self.T.append((self.now(), body.split(",")))
                time.sleep(0.005)
            # SAFETY NET: once telemetry runs, a gap > T_LOSS means we cannot see the rover -> stop + abort
            if self.T and not until_telemetry and self.now() - self.T[-1][0] > T_LOSS:
                gap, at = self.now() - self.T[-1][0], self.now()
                for _ in range(5):
                    self.s.write(framed("S,0,0")); time.sleep(0.05)
                raise SystemExit("ABORT: telemetry lost for %.2f s at t = %.1f s - STOP sent. Check the wheels "
                                 "stopped; switch motor power off if not." % (gap, at))
        return bool(self.T)

    def wait_boot(self, timeout=12.0, settle=4.0):
        if not self.pump("S,0,0", timeout, until_telemetry=True):
            self.close()
            sys.exit("ABORT: no telemetry within %.0f s - ESP32 not running (check USB / power)" % timeout)
        print("ESP32 telemetry after %.1f s" % self.T[0][0])
        self.pump("S,0,0", settle)           # gyro calibration finished, settle

    def close(self):
        try:
            self.s.write(framed("S,0,0"))
            time.sleep(0.05)
            self.s.close()
        except Exception:
            pass

    # ---------- analysis helpers ----------
    @staticmethod
    def travel(row):
        return [int(x) for x in row[2:6]]

    def phase_report(self, marks):
        """marks = [(name, index_into_T), ..., ('end', len(T))]"""
        print("%-16s %9s %9s %9s %9s | %s" % ("phase", "LF mm", "LR mm", "RF mm", "RR mm", "PWM L / R (min..max)"))
        for i, (name, a) in enumerate(marks[:-1]):
            b = marks[i + 1][1]
            if b - a < 3:
                print("%-16s no data" % name)
                continue
            d = [y - x for x, y in zip(self.travel(self.T[a][1]), self.travel(self.T[b - 1][1]))]
            pl = [int(r[1][12]) for r in self.T[a:b]]
            pr = [int(r[1][13]) for r in self.T[a:b]]
            print("%-16s %+9.1f %+9.1f %+9.1f %+9.1f | %d..%d / %d..%d" % (
                name, d[0] / 1000, d[1] / 1000, d[2] / 1000, d[3] / 1000, min(pl), max(pl), min(pr), max(pr)))

    def print_messages(self):
        keys = ("gyro", "FAULT", "WATCHDOG", "ERR", "REJECTED", "stuck boost", "re-kick")
        for k, v in Counter(m[1].split(" (peak")[0].split(", total")[0] for m in self.msgs if any(x in m[1] for x in keys)).items():
            print("ESP32 x%d: %s" % (v, k))

    def save(self, name):
        path = log_path(name)
        with open(path, "w") as f:
            f.write("t,ms,LF_um,LR_um,RF_um,RR_um,gx,gy,gz,ax,ay,az,pwmL,pwmR,flags\n")
            for t, r in self.T:
                f.write("%.3f,%s\n" % (t, ",".join(r[1:15])))
        print("log:", path)


def run_phases(name, phases, settle=4.0):
    """phases = [(label, 'S,l,r', seconds), ...]"""
    link = Link()
    link.wait_boot(settle=settle)
    marks = []
    try:
        for label, cmd, secs in phases:
            marks.append((label, len(link.T)))
            link.pump(cmd, secs)
    finally:
        marks.append(("end", len(link.T)))
        link.close()
    link.phase_report(marks)
    link.print_messages()
    link.save(name)
    return link
