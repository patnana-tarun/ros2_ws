#!/usr/bin/env python3
"""MESH VIEW BRIDGE (laptop, 2026-12-22): shows the rover in RViz from the MESH DATA ONLY.
  /mesh/map (MeshMap, from the Pi's explorer_relay) -> /base/map (nav_msgs/OccupancyGrid, latched)
  /mesh/tf  (MeshTf, 1 of every 3 /tf)              -> /base/tf  (tf2_msgs/TFMessage)
RViz is started with /tf remapped to /base/tf (mesh_view.sh), so it subscribes to NO raw rover topic
(/tf, /map, /scan ...): only the relay sends over the mesh, and the Pi's EKF / SLAM / LiDAR publish
only inside the Pi. Same domain (34) as the rover. Not shown: /tf_static (the relay does not forward it;
map -> odom -> base frames come from /tf), /scan, Nav2 plans.
Run alone: python3 mesh_view_bridge.py   (normally started by mesh_view.sh)"""
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from nav_msgs.msg import OccupancyGrid
from tf2_msgs.msg import TFMessage
from my_mesh_interfaces.msg import MeshMap, MeshTf

# subscriptions: the same QoS as the relay's publishers (explorer_relay_node.py)
MAP_IN = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                    history=HistoryPolicy.KEEP_LAST, depth=1)
TF_IN = QoSProfile(reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE,
                   history=HistoryPolicy.KEEP_LAST, depth=100)
TF_OUT = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.VOLATILE,
                    history=HistoryPolicy.KEEP_LAST, depth=100)


class Bridge:
    def __init__(self):
        self.n = rclpy.create_node('mesh_view_bridge')
        self.map_pub = self.n.create_publisher(OccupancyGrid, '/base/map', MAP_IN)
        self.tf_pub = self.n.create_publisher(TFMessage, '/base/tf', TF_OUT)
        self.n.create_subscription(MeshMap, '/mesh/map', self.on_map, MAP_IN)
        self.n.create_subscription(MeshTf, '/mesh/tf', self.on_tf, TF_IN)
        self.maps = self.tfs = 0
        self.n.create_timer(10.0, self.report)
        self.n.get_logger().info('mesh -> /base/map, /base/tf (RViz: mesh_view.sh)')

    def on_map(self, m):
        self.map_pub.publish(m.map_data)
        self.maps += 1

    def on_tf(self, m):
        self.tf_pub.publish(m.tf_data)
        self.tfs += 1

    def report(self):
        self.n.get_logger().info('last 10 s: %d maps, %d tf from the mesh' % (self.maps, self.tfs))
        self.maps = self.tfs = 0


def main():
    rclpy.init()
    b = Bridge()
    try:
        rclpy.spin(b.n)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass


if __name__ == '__main__':
    main()
