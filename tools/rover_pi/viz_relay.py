#!/usr/bin/env python3
"""VIZ RELAY (2026-12-23), ON THE PI: Nav2's planned path and the TAD frontiers for the laptop RViz.
Reads on the Pi (local, so Nav2 / the explorer never wait on the mesh) and sends a slim copy:
  /plan              (nav_msgs/Path, Nav2 planner)   -> /mesh/viz/plan       at most 60 poses, <= 1 per s
  /frontier_markers  (MarkerArray, frontier_tad_node) -> /mesh/viz/frontiers  <= 1 per 2 s (green = chosen,
                                                         orange = candidates, grey = outside the DFS window)
  /best_goal         (PoseStamped, frontier_tad_node) -> /mesh/viz/goal       <= 1 per s
Sent ONLY while something on the laptop subscribes (mesh_view.sh RViz): with the view closed it adds no
traffic to the mesh, so the communication measurements are unchanged. BEST_EFFORT, depth 1 (the next
update replaces a lost one). A separate process: if the mesh is slow, only this node waits.
Restored 2026-12-27 (removed in the 23 Dec revert). Started by virtual_explore.sh --mesh (logs/viz_relay.pid);
not yet started by explore_start.sh."""
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from nav_msgs.msg import Path
from geometry_msgs.msg import PoseStamped
from visualization_msgs.msg import MarkerArray

MAX_POSES = 60
PERIOD = {'plan': 1.0, 'frontiers': 2.0, 'goal': 1.0}


class VizRelay(Node):
    def __init__(self):
        super().__init__('viz_relay')
        out = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        local = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = {'plan': self.create_publisher(Path, '/mesh/viz/plan', out),
                    'frontiers': self.create_publisher(MarkerArray, '/mesh/viz/frontiers', out),
                    'goal': self.create_publisher(PoseStamped, '/mesh/viz/goal', out)}
        self.latest = {k: None for k in self.pub}
        self.sent_t = {k: 0.0 for k in self.pub}
        self.count = {k: 0 for k in self.pub}
        self.create_subscription(Path, '/plan', lambda m: self.keep('plan', m), local)
        self.create_subscription(MarkerArray, '/frontier_markers', lambda m: self.keep('frontiers', m), 10)
        self.create_subscription(PoseStamped, '/best_goal', lambda m: self.keep('goal', m), local)
        self.create_timer(0.25, self.tick)
        self.create_timer(60.0, self.report)

    def keep(self, k, m):
        self.latest[k] = m

    @staticmethod
    def slim(path):
        n = len(path.poses)
        if n > MAX_POSES:                    # evenly spaced, first and last kept
            idx = sorted({round(i * (n - 1) / (MAX_POSES - 1)) for i in range(MAX_POSES)})
            path.poses = [path.poses[i] for i in idx]
        return path

    def tick(self):
        now = time.monotonic()
        for k, pub in self.pub.items():
            m = self.latest[k]
            if m is None or now - self.sent_t[k] < PERIOD[k] or pub.get_subscription_count() == 0:
                continue
            pub.publish(self.slim(m) if k == 'plan' else m)
            self.latest[k] = None            # send each update once
            self.sent_t[k] = now
            self.count[k] += 1

    def report(self):
        subs = {k: p.get_subscription_count() for k, p in self.pub.items()}
        self.get_logger().info('sent in 60 s: %s | laptop subscribers: %s' % (self.count, subs))
        self.count = {k: 0 for k in self.pub}


def main():
    rclpy.init()
    n = VizRelay()
    try:
        rclpy.spin(n)
    except KeyboardInterrupt:
        pass
    finally:
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
