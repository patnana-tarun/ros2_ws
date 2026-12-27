#!/usr/bin/env python3
"""LAPTOP -> ROVER: the Pi Zero relay cycle state, once a second (integration step 2, 2026-12-27).
Reads the one-line JSON that mesh_live_zero.py --state-out=FILE writes every second (NODE state, Q-NEW4 level and
score, TQ to the rover, hops) and publishes it on /mesh/node_state (std_msgs/String, JSON):
  {"seq": N, "t": laptop send time (epoch s), "node": DIRECT|COME-BACK|JOINING|READY|RELAY|NONE,
   "level": OK|WATCH|WARNING|DEPLOY|ROVER|OFF|NONE, "q": Q-NEW4 or null, "tq": TQ to the rover or null,
   "hop": 1|2|null, "age": age of the live view's state (s)}
The live view writes only when a receiver report arrives; at a weak link that can pause for several seconds, so
the last state is sent again with its age ("age"). node/level NONE only after STALE_S (15 s) without a write: the
live view is not running (or --bg); the link may be fine. (Was 3 s: NONE twice inside COME-BACK, 27 Dec 14:18.)
BEST_EFFORT, depth 1: only the newest state matters; a lost message is counted by the rover from seq.
Information only: nothing on the rover acts on it yet (node_state_listener.py only logs).
Usage (laptop, mesh env: laptop_mesh_env.sh):  node_state_pub.py STATE_FILE      (mesh_collect_zero.sh starts it)"""
import json, os, sys, time
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from std_msgs.msg import String

STALE_S = 15.0         # no live-view write for this long = NONE (not running)


class NodeStatePub(Node):
    def __init__(self, path):
        super().__init__('node_state_pub')
        self.path, self.seq = path, 0
        qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.pub = self.create_publisher(String, '/mesh/node_state', qos)
        self.create_timer(1.0, self.tick)
        self.get_logger().info('publishing /mesh/node_state at 1 Hz from %s' % path)

    def tick(self):
        now = time.time()
        st = {}
        try:
            age = now - os.path.getmtime(self.path)
            with open(self.path) as f:
                st = json.loads(f.read() or '{}')
        except (OSError, ValueError):
            age = None
        if age is None or age > STALE_S:
            st = {'node': 'NONE', 'level': 'NONE'}
        self.seq += 1
        msg = {'seq': self.seq, 't': round(now, 3), 'node': st.get('node', 'NONE'),
               'level': st.get('level', 'NONE'), 'q': st.get('q'), 'tq': st.get('tq'), 'hop': st.get('hop'),
               'age': None if age is None else round(age, 1)}
        self.pub.publish(String(data=json.dumps(msg)))


def main():
    if len(sys.argv) < 2 or sys.argv[1].startswith('-'):
        sys.exit(__doc__)
    rclpy.init(args=sys.argv[2:])
    n = NodeStatePub(sys.argv[1])
    try:
        rclpy.spin(n)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
