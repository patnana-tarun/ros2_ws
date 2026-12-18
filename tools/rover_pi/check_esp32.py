#!/usr/bin/env python3
"""Is the ESP32 alive? Opens the port (this resets the ESP32), reads 10 s, reports the boot.
No motor commands are sent.   Usage: ./check_esp32.py"""
import collections, re, time
import serial
from rover_link import PORT, log_path
import os, sys
if not os.path.exists(PORT):
    sys.exit("ESP32 NOT FOUND at %s (USB unplugged or not powered)" % PORT)
s = serial.Serial(); s.port, s.baudrate, s.timeout = PORT, 115200, 0.05
s.dtr = s.rts = False; s.open()
t = time.time(); b = b""
while time.time() - t < 10:
    b += s.read(4096)
s.close()
txt = b.decode(errors="replace"); L = txt.splitlines()
csv = [l for l in L if l[:1].isdigit() and l.count(",") > 25]
i = txt.find("# IMU")
print("bytes %d | ROM boot banners %d | reset reasons %s" % (len(b), txt.count("ets Jul"),
      collections.Counter(re.findall(r"rst:0x[0-9a-f]+ \([A-Z_]+\)", txt)).most_common(3)))
print("BOOTED OK" if i >= 0 else "NOT BOOTED (junk only = ESP32 held in reset / unpowered)",
      "| data rows %d | last uptime %s ms" % (len(csv), csv[-1].split(",")[0] if csv else "-"))
for l in L:
    if l.startswith("#"):
        print("  ", l[:110])
open(log_path("check_esp32", "txt"), "w").write(txt)
