#!/usr/bin/env python3
"""
Explorer-side relay: forward /map and /tf onto the mesh from one process.

Behavior (no map-in-flight throttle):
  - Map: with map_publish_period_sec = 0 (default) every /map is
    forwarded as it arrives; SLAM itself publishes one every 3 s
    (map_update_interval). With a period > 0, the latest /map is instead
    published on that timer, whether or not it changed. RELIABLE +
    TRANSIENT_LOCAL. The map heartbeat is also sent right after each
    map, so the receiver's expected count is exact rather than up to
    1 s stale.
  - TF: 1 of every tf_decimation (3) /tf messages is forwarded. The
    robot's own nodes use /tf at full rate (EKF 30 Hz, SLAM 50 Hz,
    robot_state_publisher 20 Hz); only the mesh gets a third. Raw /tf
    never crosses the mesh unless a remote node subscribes to it.
    Counted per tf source (the set of child frames in the message), so
    each source keeps a third of its own rate; one shared counter over
    the mixed stream could alias and starve one source. Skipped messages use no sequence_id, so the
    receiver's expected count is already the forwarded third.
  - MeshTf.map_in_flight is kept in the message (changing it would break
    the receiver's interface) but is always False now.
  - Map compression (2026-12-26, map_codec.py): parameter map_compression,
    default from the environment variable MESH_MAP_COMPRESSION, else 'none'.
    'z2' = the cells are packed (2 bits per cell + zlib, lossless, CRC)
    into the same MeshMap / OccupancyGrid (info unchanged); the laptop
    receiver unpacks them. 'none' = raw maps, exactly as before.

Timers and transmission_stamp use wall time even with use_sim_time:=true.
Mesh airtime and the receiver's latency measurement are both wall-clock
quantities; sim time would make the publish and heartbeat rates depend
on Gazebo's real-time factor and give the receiver stamps it can't
compare against its own clock.
"""

import array
import os
import random
import time

from my_mesh_interfaces.msg import MeshMap, MeshTf, SenderStatus
from nav_msgs.msg import OccupancyGrid
import rclpy
from rclpy.clock import Clock, ClockType
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from tf2_msgs.msg import TFMessage

from mesh_nodes import map_codec


class ExplorerRelayNode(Node):
    """Relay /map and /tf to /mesh/* with an envelope, at fixed reduced rates."""

    def __init__(self):
        super().__init__('explorer_relay_node')

        # ---- parameters ----
        self.declare_parameter('map_publish_period_sec', 0.0)
        self.declare_parameter('tf_decimation', 3)
        self.declare_parameter('map_compression', os.environ.get('MESH_MAP_COMPRESSION', 'none'))

        self.map_publish_period = max(
            0.0, float(self.get_parameter('map_publish_period_sec').value))
        self.tf_decimation = max(1, int(self.get_parameter('tf_decimation').value))
        self.map_compression = str(self.get_parameter('map_compression').value).strip().lower()
        if self.map_compression not in ('none', 'z2'):
            self.get_logger().warn(f"map_compression '{self.map_compression}' unknown: using 'none'")
            self.map_compression = 'none'
        self._pack_stats = []      # (raw bytes, packed bytes, ms) since the last log line
        self._pack_mode = None

        self.get_logger().info(
            'Map: ' + (f'every {self.map_publish_period}s' if self.map_publish_period > 0
                        else 'each /map as it arrives') +
            f', TF 1 of every {self.tf_decimation} messages'
            f', map compression {self.map_compression}')

        # ---- clocks: wall time regardless of use_sim_time (see module doc) ----
        self._stamp_clock = Clock(clock_type=ClockType.SYSTEM_TIME)
        self._timer_clock = Clock(clock_type=ClockType.STEADY_TIME)

        # ---- shared session for this node's lifetime ----
        self.session_id = random.getrandbits(63)
        self.map_sequence_counter = 0
        self.tf_sequence_counter = 0

        # ---- latest /map, sent on the map timer ----
        self._latest_map = None

        # ---- tf decimation: messages seen per tf source ----
        self._tf_seen = {}

        # ==================== MAP side ====================
        map_qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
        )
        self.raw_map_sub = self.create_subscription(
            OccupancyGrid, '/map', self.map_callback, map_qos)
        self.mesh_map_pub = self.create_publisher(
            MeshMap, '/mesh/map', map_qos)
        self.map_status_pub = self.create_publisher(
            SenderStatus, '/mesh/map_status', 10)
        self.create_timer(1.0, self.publish_map_status, clock=self._timer_clock)
        if self.map_publish_period > 0.0:
            self.create_timer(self.map_publish_period, self.publish_map,
                              clock=self._timer_clock)

        # ==================== TF side ====================
        # BEST_EFFORT, not RELIABLE: tf is high-rate and self-healing (a
        # dropped sample is corrected by the next one, see tf_callback
        # below), so paying for DDS retransmission on a lossy mesh link
        # just adds latency/airtime for no real benefit. RELIABLE stays
        # reserved for map, where a lost packet has no "next sample" to
        # fix it. Must match the receiver's mesh_sub QoS (tf_rolling_
        # metrics_node.py) -- a RELIABLE subscriber can't connect to a
        # BEST_EFFORT publisher in DDS.
        tf_qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
            history=HistoryPolicy.KEEP_LAST,
            depth=100,
        )
        self.raw_tf_sub = self.create_subscription(
            TFMessage, '/tf', self.tf_callback, tf_qos)
        self.mesh_tf_pub = self.create_publisher(
            MeshTf, '/mesh/tf', tf_qos)
        self.tf_status_pub = self.create_publisher(
            SenderStatus, '/mesh/tf_status', 10)
        # 5Hz, not 1Hz: the receiver's rolling-window PDR expected-count
        # is derived from these heartbeats (see _expected_over_span in
        # tf_rolling_metrics_node.py). With a 1s heartbeat a rolling
        # window edge could use a sample stale by up to ~1s, over/under-
        # estimating "expected" (seen in practice while the old map
        # throttle switched on and off within a second). SenderStatus is
        # two uint64s; 5Hz adds negligible airtime.
        self.create_timer(0.2, self.publish_tf_status, clock=self._timer_clock)

        self.get_logger().info(
            f'Explorer Relay Node initialized. session_id={self.session_id}')

    # ------------------------------------------------------------------
    def map_callback(self, raw_msg: OccupancyGrid):
        """Forward /map now, or keep it for the publish_map timer."""
        self._latest_map = raw_msg
        if self.map_publish_period == 0.0:
            self.publish_map()

    def publish_map(self):
        """Wrap the latest /map in the envelope and publish it."""
        if self._latest_map is None:
            return
        self.map_sequence_counter += 1

        mesh_msg = MeshMap()
        mesh_msg.session_id = self.session_id
        mesh_msg.sequence_id = self.map_sequence_counter
        mesh_msg.transmission_stamp = self._stamp_clock.now().to_msg()
        mesh_msg.map_data = (self._packed(self._latest_map) if self.map_compression == 'z2'
                             else self._latest_map)

        self.mesh_map_pub.publish(mesh_msg)
        # Heartbeat straight away, so the receiver's expected map count
        # includes this map as soon as it could have arrived.
        self.publish_map_status()

    def _packed(self, m: OccupancyGrid) -> OccupancyGrid:
        """A copy of m with the cells packed (map_codec); m itself is not changed."""
        t0 = time.perf_counter()
        raw = m.data.tobytes() if isinstance(m.data, array.array) else bytes(array.array('b', m.data))
        data, mode = map_codec.pack(raw, m.info.width, m.info.height)
        out = OccupancyGrid()
        out.header = m.header
        out.info = m.info
        out.data = array.array('b', data)
        ms = (time.perf_counter() - t0) * 1000.0
        self._pack_stats.append((len(raw), len(data), ms))
        if mode != self._pack_mode or len(self._pack_stats) >= 20:
            n = len(self._pack_stats)
            self.get_logger().info(
                'map packed (mode %d%s): last %d -> %d bytes (%.0fx), mean %.1f ms over %d maps'
                % (mode, ' = 2 bits/cell' if mode == map_codec.MODE_2BIT else ' = zlib, cells not 3-valued',
                   len(raw), len(data), len(raw) / max(len(data), 1),
                   sum(x[2] for x in self._pack_stats) / n, n))
            self._pack_mode, self._pack_stats = mode, []
        return out

    def publish_map_status(self):
        """Publish the map heartbeat (session + last map sequence sent)."""
        status = SenderStatus()
        status.session_id = self.session_id
        status.last_sequence_sent = self.map_sequence_counter
        self.map_status_pub.publish(status)

    # ------------------------------------------------------------------
    def tf_callback(self, raw_msg: TFMessage):
        """Forward 1 of every tf_decimation /tf messages per tf source."""
        source = tuple(sorted(t.child_frame_id for t in raw_msg.transforms))
        seen = self._tf_seen.get(source, 0)
        self._tf_seen[source] = seen + 1
        if seen % self.tf_decimation != 0:
            # Skipped on purpose, not a loss: tf self-heals via the next
            # forwarded sample, and no sequence_id is used.
            return

        self.tf_sequence_counter += 1

        mesh_msg = MeshTf()
        mesh_msg.session_id = self.session_id
        mesh_msg.sequence_id = self.tf_sequence_counter
        mesh_msg.tf_data = raw_msg
        mesh_msg.transmission_stamp = self._stamp_clock.now().to_msg()
        mesh_msg.map_in_flight = False  # throttle removed; field kept for the interface

        self.mesh_tf_pub.publish(mesh_msg)

    def publish_tf_status(self):
        """Publish the TF heartbeat (session + last TF sequence sent)."""
        status = SenderStatus()
        status.session_id = self.session_id
        status.last_sequence_sent = self.tf_sequence_counter
        self.tf_status_pub.publish(status)


def main(args=None):
    rclpy.init(args=args)
    node = ExplorerRelayNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        # try_shutdown: on Ctrl+C the SIGINT handler has usually shut the
        # context down already, and a second rclpy.shutdown() raises.
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
