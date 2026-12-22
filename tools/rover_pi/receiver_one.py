#!/usr/bin/env python3
"""RECEIVER, ONE PROCESS (laptop, 2026-12-22): the single-threaded receiver (mesh_nodes.tf_rolling_metrics_st_node,
unchanged) + raw_mesh_event_logger (unchanged) + the RViz outputs, all in ONE process = one DDS participant.
Why: the Pi's relay sends a separate copy of /mesh/map and /mesh/tf to every laptop PROCESS that reads them
(receiver_st.launch.py = 2 processes = 2 copies; the old mesh_view_bridge.py = a 3rd). One process = one copy.
Extra outputs (published after the receiver has stamped and counted the message):
  /base/map (nav_msgs/OccupancyGrid, reliable + latched)  from /mesh/map
  /base/tf  (tf2_msgs/TFMessage, reliable)                 from /mesh/tf   (RViz's TF listener needs reliable;
                                                            the receiver's own /tf_recovered is best effort)
Started by laptop_mesh.sh start one (the default since 2026-12-22); same parameters file and node names as
receiver_st.launch.py, same start / stop / exit commands on /mesh/logger_cmd."""
import rclpy
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from nav_msgs.msg import OccupancyGrid
from tf2_msgs.msg import TFMessage
from mesh_nodes.tf_rolling_metrics_st_node import TfRollingMetricsStNode
from mesh_nodes.raw_mesh_event_logger import RawMeshEventLogger

LATCHED = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     history=HistoryPolicy.KEEP_LAST, depth=1)
TF_OUT = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.VOLATILE,
                    history=HistoryPolicy.KEEP_LAST, depth=100)


class ReceiverWithView(TfRollingMetricsStNode):
    def __init__(self):
        super().__init__()
        self.base_map_pub = self.create_publisher(OccupancyGrid, '/base/map', LATCHED)
        self.base_tf_pub = self.create_publisher(TFMessage, '/base/tf', TF_OUT)
        self.get_logger().info('ONE-PROCESS receiver: + raw logger, + /base/map and /base/tf for RViz')

    def mesh_callback(self, mesh_msg):
        super().mesh_callback(mesh_msg)          # stamp + count first
        self.base_tf_pub.publish(mesh_msg.tf_data)

    def map_callback(self, mesh_msg):
        super().map_callback(mesh_msg)
        self.base_map_pub.publish(mesh_msg.map_data)


def main():
    rclpy.init()
    node, raw = ReceiverWithView(), RawMeshEventLogger()
    ex = SingleThreadedExecutor()
    ex.add_node(node)
    ex.add_node(raw)
    try:
        while rclpy.ok() and not node.exit_requested.is_set():
            ex.spin_once(timeout_sec=0.2)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except Exception as e:
        node.bb.exception('FATAL', e)
        raise
    finally:
        ex.shutdown()
        raw.destroy_node()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
