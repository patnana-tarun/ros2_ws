#!/usr/bin/env python3
"""Writes the SLAM map as a picture every 3 s for the laptop viewer (watch_map.sh):
~/rover_tests/logs/map_live.png = /map (white free, black wall, grey unknown), path (blue),
robot (red dot + heading line, from TF map -> base_footprint), current scan (green), 1 m grid ticks."""
import math, os, time
import rclpy, tf2_ros
from PIL import Image, ImageDraw
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
from nav_msgs.msg import OccupancyGrid
from sensor_msgs.msg import LaserScan

import signal, sys
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser('~/rover_tests/logs/map_live.png')
SCALE = 4                                    # screen pixels per map cell (5 cm -> 4 px)
rclpy.init(); n = rclpy.create_node('map_live')
st = {'map': None, 'scan': None}; path = []
q = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)
n.create_subscription(OccupancyGrid, 'map', lambda m: st.__setitem__('map', m), q)
n.create_subscription(LaserScan, 'scan', lambda m: st.__setitem__('scan', m), qos_profile_sensor_data)
tfb = tf2_ros.Buffer(); tf2_ros.TransformListener(tfb, n)


def pose(child):
    t = tfb.lookup_transform('map', child, rclpy.time.Time()).transform
    return t.translation.x, t.translation.y, 2 * math.atan2(t.rotation.z, t.rotation.w)


last = 0


def loop():
    global last
    while rclpy.ok():
        rclpy.spin_once(n, timeout_sec=0.05)
        try:
            p = pose('base_footprint')
            if not path or math.hypot(p[0] - path[-1][0], p[1] - path[-1][1]) > 0.03:
                path.append(p)
        except Exception:                         # noqa: BLE001
            p = None
        m = st['map']
        if m is None or time.time() - last < 3.0:
            continue
        last = time.time()
        w, h, res = m.info.width, m.info.height, m.info.resolution
        ox, oy = m.info.origin.position.x, m.info.origin.position.y
        img = Image.new('RGB', (w, h))
        px = img.load()
        for i, v in enumerate(m.data):
            x, y = i % w, h - 1 - i // w
            px[x, y] = (205, 205, 205) if v < 0 else (255, 255, 255) if v < 25 else (0, 0, 0) if v > 65 else (120, 120, 120)
        img = img.resize((w * SCALE, h * SCALE), Image.NEAREST)
        d = ImageDraw.Draw(img)
        to_px = lambda x, y: ((x - ox) / res * SCALE, (h - (y - oy) / res) * SCALE)
        for gx in range(math.ceil(ox), math.floor(ox + w * res) + 1):       # 1 m ticks
            d.line([to_px(gx, oy), to_px(gx, oy + 0.15)], fill=(150, 0, 150))
        for gy in range(math.ceil(oy), math.floor(oy + h * res) + 1):
            d.line([to_px(ox, gy), to_px(ox + 0.15, gy)], fill=(150, 0, 150))
        if len(path) > 1:
            d.line([to_px(a, b) for a, b, _ in path], fill=(0, 90, 255), width=2)
        s = st['scan']
        if s is not None:
            try:
                lx, ly, lth = pose(s.header.frame_id)
                for i, r in enumerate(s.ranges):
                    if math.isfinite(r):
                        a = lth + s.angle_min + i * s.angle_increment
                        cx, cy = to_px(lx + r * math.cos(a), ly + r * math.sin(a))
                        d.rectangle([cx - 1, cy - 1, cx + 1, cy + 1], fill=(0, 170, 0))
            except Exception:                     # noqa: BLE001
                pass
        if p:
            cx, cy = to_px(p[0], p[1])
            d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=(230, 0, 0))
            hx, hy = to_px(p[0] + 0.3 * math.cos(p[2]), p[1] + 0.3 * math.sin(p[2]))
            d.line([cx, cy, hx, hy], fill=(230, 0, 0), width=3)
        d.text((5, 5), '%s  %dx%d cells  %.1fx%.1f m  robot %s' % (time.strftime('%H:%M:%S'), w, h, w * res, h * res,
                   '(%.2f, %.2f, %.0f deg)' % (p[0], p[1], math.degrees(p[2])) if p else '?'), fill=(200, 0, 0))
        img.save(OUT + '.tmp.png'); os.replace(OUT + '.tmp.png', OUT)


try:
    loop()
except (KeyboardInterrupt, SystemExit):
    pass
except Exception as e:                         # noqa: BLE001 - shutdown races
    if rclpy.ok():
        raise
