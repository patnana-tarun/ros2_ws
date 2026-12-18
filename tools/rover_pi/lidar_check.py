#!/usr/bin/env python3
"""Watch /scan (x2_lidar must be running) and print a summary every 5 s, then a final verdict.
Angles are ROS angles: counter-clockwise positive, 0 = scan 0 deg (= robot forward once
angle_offset_deg is calibrated), +90 = left, -90 = right.
Usage: ./lidar_check.py [seconds=60]      (normally started by ./lidar_check.sh)"""
import math, statistics, sys, time
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from rover_link import log_path

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
DIRS = [(0, "front 0"), (90, "left +90"), (180, "back 180"), (-90, "right -90")]


def deg_of(m, i):
    return math.degrees(m.angle_min + i * m.angle_increment)


def at(m, deg, half=3):
    """Median valid range within +-half deg of deg (None if nothing valid)."""
    c = [r for i, r in enumerate(m.ranges) if math.isfinite(r)
         and abs((deg_of(m, i) - deg + 180) % 360 - 180) <= half]
    return statistics.median(c) if c else None


def main():
    rclpy.init()
    n = Node("lidar_check")
    scans = []
    n.create_subscription(LaserScan, "scan", lambda m: scans.append((time.time(), m)),
                          qos_profile_sensor_data)
    t0 = time.time()
    while not scans and time.time() - t0 < 15:
        rclpy.spin_once(n, timeout_sec=0.05)
    if not scans:
        print("FAIL: no /scan in 15 s (is x2_lidar running? see logs/x2_lidar_last.log)")
        sys.exit(1)
    m = scans[-1][1]
    print("frame %s | %d ranges | angle %.1f..%.1f deg step %.2f | range %.2f..%.2f m"
          % (m.header.frame_id, len(m.ranges), math.degrees(m.angle_min), math.degrees(m.angle_max),
             math.degrees(m.angle_increment), m.range_min, m.range_max))
    scans.clear()
    log = open(log_path("lidar_check", "csv"), "w")
    log.write("t_s,n_ranges,valid,front_m,left_m,back_m,right_m,nearest_m,nearest_deg\n")
    t0 = last = time.time(); allv = []; gaps = []
    prev = None
    while time.time() - t0 < SECONDS:
        rclpy.spin_once(n, timeout_sec=0.05)
        while scans:
            t, m = scans.pop(0)
            if prev is not None:
                gaps.append(t - prev)
            prev = t
            v = [(r, deg_of(m, i)) for i, r in enumerate(m.ranges) if math.isfinite(r)]
            allv.append(len(v))
            near = min(v) if v else (math.nan, math.nan)
            d = [at(m, a) for a, _ in DIRS]
            log.write("%.3f,%d,%d,%s,%.3f,%.1f\n" % (t - t0, len(m.ranges), len(v),
                      ",".join("" if x is None else "%.3f" % x for x in d), near[0], near[1]))
            lastm, lastnear, lastd = m, near, d
        if time.time() - last >= 5 and allv:
            last = time.time()
            k = len(gaps[-60:])
            hz = k / sum(gaps[-60:]) if k else 0
            print("%5.0f s | %4.1f Hz | valid %3d | %s | nearest %.2f m at %+.0f deg"
                  % (last - t0, hz, allv[-1],
                     "  ".join("%s %s" % (name, "-" if x is None else "%.2f" % x)
                               for (_, name), x in zip(DIRS, lastd)), lastnear[0], lastnear[1]))
    log.close()
    n.destroy_node(); rclpy.shutdown()
    hz = len(gaps) / sum(gaps) if gaps else 0
    worst = max(gaps) if gaps else 0
    ok = 10.0 <= hz <= 13.0 and len(lastm.ranges) == 360 and min(allv) >= 150 and worst < 0.5
    print("SUMMARY: %d scans | %.2f Hz | longest gap %.2f s | valid min/mean/max %d/%.0f/%d | %s"
          % (len(allv), hz, worst, min(allv), sum(allv) / len(allv), max(allv),
             "PASS" if ok else "CHECK (want 10-13 Hz, 360 ranges, valid >= 150, no gap >= 0.5 s)"))


if __name__ == "__main__":
    main()
