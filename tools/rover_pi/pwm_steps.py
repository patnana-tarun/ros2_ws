#!/usr/bin/env python3
"""WHEELS LIFTED. Open-loop PWM steps, all wheels forward, 3 s each: 90 110 130 150 170 190.
Shows each wheel's speed and slot period per PWM -> encoder health + motor strength / battery.
Reference 2026-12-10 (lifted, weak battery): PWM 130 -> 0.23 m/s, 190 -> 0.52 m/s.
Usage: ./pwm_steps.py [pwm pwm ...]"""
import statistics as st, sys, time
import serial
from rover_link import PORT, log_path
steps = [int(x) for x in sys.argv[1:]] or [90, 110, 130, 150, 170, 190]
s = serial.Serial(); s.port, s.baudrate, s.timeout = PORT, 115200, 0
s.dtr = s.rts = False; s.open()
buf = b""; rows = []; msgs = []; t0 = time.time()
def pump(secs, keep=False):
    global buf
    end = time.time() + secs; nk = 0
    while time.time() < end:
        if keep and time.time() > nk:
            s.write(b" "); nk = time.time() + 0.3          # bench keep-alive (1 s watchdog)
        buf += s.read(4096); *ls, buf = buf.split(b"\n")
        for l in ls:
            l = l.decode(errors="replace").strip()
            if l.startswith("#"): msgs.append(l)
            else:
                p = l.split(",")
                if len(p) == 31 and p[0].isdigit():
                    try: rows.append((time.time() - t0, [float(x) for x in p]))
                    except ValueError: pass
        time.sleep(0.005)
end = time.time() + 12
while time.time() < end and len(rows) < 5: pump(0.2)
if len(rows) < 5: sys.exit("ABORT: ESP32 not running")
print("ESP32 running"); pump(3.0)
s.write(b"r"); pump(0.3); s.write(b"o"); pump(0.6); s.write(b"w"); pump(0.3)
cur = 0; marks = []
try:
    for p in steps:
        while cur < p:
            k = b">" if p - cur >= 10 else b"."
            s.write(k); cur += 10 if k == b">" else 2; time.sleep(0.02)
        marks.append((p, time.time() - t0)); pump(3.0, keep=True)
finally:
    marks.append((None, time.time() - t0))
    s.write(b"x"); pump(0.5); s.write(b"o"); pump(0.8); s.write(b"x"); pump(0.3); s.close()
MPC = 3.14159 * 0.0657 / 40
print(" PWM |   LF m/s   LR m/s   RF m/s   RR m/s | median period ms LF/LR/RF/RR | max period ms")
for i, (p, ta) in enumerate(marks[:-1]):
    tb = marks[i + 1][1]; w = [r for t, r in rows if ta + 1.0 < t < tb]
    if len(w) < 5: print(" %3d | no data" % p); continue
    dt = (w[-1][0] - w[0][0]) / 1000
    v = [(w[-1][20 + k] - w[0][20 + k]) * MPC / dt for k in range(4)]
    per = [[r[15 + k] / 1000 for r in w if r[15 + k] > 0] for k in range(4)]
    med = ["%5.1f" % st.median(x) if x else "  -  " for x in per]
    mx = ["%5.0f" % max(x) if x else "  -  " for x in per]
    print(" %3d | %7.3f  %7.3f  %7.3f  %7.3f | %s | %s" % (p, *v, " ".join(med), " ".join(mx)))
for m in msgs:
    if any(k in m for k in ("FAULT", "WATCHDOG", "stall")): print("ESP32:", m[:120])
path = log_path("pwm_steps")
with open(path, "w") as f:
    for t, r in rows: f.write("%.3f,%s\n" % (t, ",".join("%g" % x for x in r)))
print("log:", path)
