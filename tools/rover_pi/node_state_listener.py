#!/usr/bin/env python3
"""ROVER: log the laptop's relay cycle state (/mesh/node_state from node_state_pub.py), integration step 3,
2026-12-27. ONLY LOGS: it publishes nothing and the rover does not act on it.
- CSV, one row per message: rover time, seq, laptop time, delay (ms, needs synced clocks), messages lost
  before it (seq gap), NODE state, Q-NEW4 level, Q, TQ, hops.
- Events (stdout): every NODE / level change, and the rover's OWN link check: no message for LOST_S seconds
  -> LINK-LOST (at a dead link the laptop cannot tell the rover anything), LINK-BACK when messages return.
- At the end: messages, lost, delay p50 / p95 / max.
Usage (rover, mesh env):  node_state_listener.py CSV [--lost-s=5]      (mesh_collect_zero.sh starts it)"""
import csv, json, sys, time
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from std_msgs.msg import String

ARGS = [a for a in sys.argv[1:] if not a.startswith('-')]
LOST_S = float(next((a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--lost-s=')), 5.0))


def hms(t):
    return time.strftime('%H:%M:%S', time.localtime(t)) + '.%d' % int((t % 1) * 10)


class NodeStateListener(Node):
    def __init__(self, path):
        super().__init__('node_state_listener')
        self.f = open(path, 'w', newline='')
        self.w = csv.writer(self.f)
        self.w.writerow(['rover_t', 'seq', 'laptop_t', 'delay_ms', 'lost_before', 'node', 'level', 'q', 'tq',
                         'hop', 'state_age_s'])
        self.last_seq = self.last_t = None
        self.node = self.level = None
        self.lost_since = None          # rover time the link was declared lost
        self.n = self.lost = 0
        self.delays = []
        qos = QoSProfile(depth=10, history=HistoryPolicy.KEEP_LAST, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.create_subscription(String, '/mesh/node_state', self.on_msg, qos)
        self.create_timer(0.5, self.check)
        self.t0 = time.time()
        self.event('listening on /mesh/node_state (LINK-LOST after %.0f s without a message), CSV %s'
                   % (LOST_S, path))

    def event(self, text):
        print('%s  %s' % (hms(time.time()), text), flush=True)

    def on_msg(self, m):
        now = time.time()
        try:
            d = json.loads(m.data)
        except ValueError:
            return
        seq = d.get('seq')
        gap = 0
        if isinstance(seq, int) and self.last_seq is not None:
            if seq <= self.last_seq:     # the publisher restarted
                self.event('publisher restarted (seq %s -> %s)' % (self.last_seq, seq))
            else:
                gap = seq - self.last_seq - 1
        self.lost += gap
        delay = (now - d['t']) * 1000 if isinstance(d.get('t'), (int, float)) else None
        if delay is not None:
            self.delays.append(delay)
        self.n += 1
        if self.lost_since is not None:
            self.event('LINK-BACK after %.1f s without a message (%d lost), NODE %s, level %s'
                       % (now - self.lost_since, gap, d.get('node'), d.get('level')))
            self.lost_since = None
        if d.get('node') != self.node:
            self.event('NODE %s -> %s' % (self.node, d.get('node')))
            self.node = d.get('node')
        if d.get('level') != self.level:
            self.event('level %s -> %s' % (self.level, d.get('level')))
            self.level = d.get('level')
        self.last_seq, self.last_t = seq, now
        self.w.writerow(['%.3f' % now, seq, d.get('t'), '' if delay is None else '%.1f' % delay, gap,
                         d.get('node'), d.get('level'), d.get('q'), d.get('tq'), d.get('hop'), d.get('age')])
        self.f.flush()

    def check(self):
        now = time.time()
        ref = self.last_t if self.last_t is not None else self.t0
        if self.lost_since is None and now - ref > LOST_S:
            self.lost_since = ref
            self.event('LINK-LOST: no message for %.0f s (last seq %s, NODE %s, level %s)'
                       % (LOST_S, self.last_seq, self.node, self.level))

    def summary(self):
        ds = sorted(self.delays)
        pct = lambda p: ds[min(len(ds) - 1, int(p * len(ds)))] if ds else float('nan')
        self.event('END: %d messages, %d lost, delay ms p50 %.0f p95 %.0f max %.0f'
                   % (self.n, self.lost, pct(0.5), pct(0.95), ds[-1] if ds else float('nan')))
        self.f.close()


def main():
    if not ARGS:
        sys.exit(__doc__)
    rclpy.init(args=None)
    n = NodeStateListener(ARGS[0])
    try:
        rclpy.spin(n)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        n.summary()
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
