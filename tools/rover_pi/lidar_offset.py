#!/usr/bin/env python3
"""angle_offset_deg helper (x2_lidar must be running; ./lidar_offset.sh starts it).
Averages /scan for a few seconds (median per 1-deg bin), splits it into objects at range jumps and
lists every object closer than MAX m: angle span, centre angle, nearest point, and for objects
wider than 10 deg a straight-line fit -> the PERPENDICULAR angle + distance (a flat wall or box face:
the perpendicular points straight at it). Angles are ROS angles: CCW positive, +90 = left.
Usage: ./lidar_offset.py [seconds=3] [max_m=1.2]"""
import math, statistics, sys, time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
MAX = float(sys.argv[2]) if len(sys.argv) > 2 else 1.2
JUMP = 0.10                                   # range step that separates two objects (m)


def wrap(a):
    return (a + 180) % 360 - 180


def main():
    rclpy.init(); n = rclpy.create_node("lidar_offset"); S = []
    n.create_subscription(LaserScan, "scan", S.append, qos_profile_sensor_data)
    t0 = time.time()
    while not S and time.time() - t0 < 15:
        rclpy.spin_once(n, timeout_sec=0.05)
    if not S:
        sys.exit("FAIL: no /scan")
    S.clear(); t0 = time.time()
    while time.time() - t0 < SECONDS:
        rclpy.spin_once(n, timeout_sec=0.05)
    m = S[-1]; N = len(m.ranges)
    ang = [math.degrees(m.angle_min + i * m.angle_increment) for i in range(N)]
    med = []
    for i in range(N):
        v = [s.ranges[i] for s in S if math.isfinite(s.ranges[i])]
        med.append(statistics.median(v) if len(v) >= len(S) / 3 else math.inf)
    print("%d scans averaged | valid bins %d/%d" % (len(S), sum(map(math.isfinite, med)), N))
    # objects = runs of valid bins (single empty bins bridged) without a range jump
    near = [i for i in range(N) if med[i] < MAX]
    if not near:
        print("nothing closer than %.1f m" % MAX); return
    start = next((i for i in range(N) if med[i] >= MAX and med[(i + 1) % N] < MAX), 0)
    objs, cur, last_r, gap = [], [], None, 0
    for k in range(1, N + 1):
        i = (start + k) % N; r = med[i]
        if not math.isfinite(r) and gap < 1 and cur:
            gap += 1; continue
        if r < MAX and (last_r is None or abs(r - last_r) < JUMP):
            cur.append(i); last_r = r; gap = 0; continue
        if cur: objs.append(cur)
        cur, last_r, gap = ([i], r, 0) if r < MAX else ([], None, 0)
    if cur: objs.append(cur)
    for o in objs:
        a0, a1 = ang[o[0]], ang[o[-1]]
        span = (a1 - a0) % 360 + 1
        centre = wrap(a0 + (span - 1) / 2)
        j = min(o, key=lambda i: med[i])
        line = ""
        if span >= 10 and len(o) >= 6:
            P = [(med[i] * math.cos(math.radians(ang[i])), med[i] * math.sin(math.radians(ang[i]))) for i in o]
            mx = sum(p[0] for p in P) / len(P); my = sum(p[1] for p in P) / len(P)
            sxx = sum((p[0] - mx) ** 2 for p in P); syy = sum((p[1] - my) ** 2 for p in P)
            sxy = sum((p[0] - mx) * (p[1] - my) for p in P)
            th = 0.5 * math.atan2(2 * sxy, sxx - syy)          # line direction
            nx, ny = -math.sin(th), math.cos(th)                # line normal
            d = mx * nx + my * ny
            if d < 0: nx, ny, d = -nx, -ny, -d
            rms = math.sqrt(sum(((p[0] - mx) * nx + (p[1] - my) * ny) ** 2 for p in P) / len(P))
            line = " | line fit: perpendicular %+6.1f deg at %.3f m (rms %.1f cm)" % (
                math.degrees(math.atan2(ny, nx)), d, rms * 100)
        print("object %+6.0f..%+4.0f deg (%3.0f deg wide) centre %+6.1f | nearest %.3f m at %+4.0f deg%s"
              % (a0, a1, span, centre, med[j], ang[j], line))
    n.destroy_node(); rclpy.shutdown()


if __name__ == "__main__":
    main()
