#!/usr/bin/env python3
"""Talk to the Explorer Rover ESP32: send key sequences, log every line.

Usage:
  rover_serial.py LOGFILE STEP [STEP ...]
STEP = KEYS@SECONDS   send KEYS (each char is one key), then wait SECONDS
       @SECONDS       just wait
       KEYS*N@SECONDS repeat (send KEYS, wait SECONDS) N times
Example (ramp left side open-loop, 2 PWM every 0.5 s, 60 times):
  rover_serial.py logs/start_left.csv 'o@0.3' '1@0.3' '.*60@0.5' 'x@0.5'
Every log line is prefixed with the laptop clock time "HH:MM:SS.t,".
Lines starting with '#' and the banner are kept in the log too.
Always ends by sending 'x' (stop).
"""
import sys
import time
import serial

PORT = "/dev/ttyUSB0"
BAUD = 115200


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    logpath, steps = sys.argv[1], sys.argv[2:]

    ser = serial.Serial(PORT, BAUD, timeout=0.05)
    # Opening the port toggles DTR/RTS and resets the ESP32 on most boards.
    t0 = time.time()
    buf = b""
    lines = []

    def pump(duration):
        nonlocal buf
        end = time.time() + duration
        while time.time() < end:
            data = ser.read(4096)
            if data:
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    s = line.decode(errors="replace").rstrip("\r")
                    lines.append(time.strftime("%H:%M:%S", time.localtime()) + f".{int((time.time()%1)*10)}," + s)
                    if s.startswith("#") or not s[:1].isdigit():
                        print(f"[{time.time()-t0:6.2f}] {s}")

    try:
        for step in steps:
            keys, _, secs = step.rpartition("@")
            secs = float(secs)
            reps = 1
            if "*" in keys:
                keys, reps = keys.rsplit("*", 1)
                reps = int(reps)
            for _ in range(reps):
                if keys:
                    ser.write(keys.encode())
                pump(secs)
    finally:
        ser.write(b"x")
        pump(0.3)
        ser.close()
        with open(logpath, "w") as f:
            f.write("\n".join(lines) + "\n")
        n_csv = sum(1 for s in lines if s.split(",", 1)[1][:1].isdigit())
        print(f"--- {len(lines)} lines ({n_csv} CSV rows) saved to {logpath}")


if __name__ == "__main__":
    main()
