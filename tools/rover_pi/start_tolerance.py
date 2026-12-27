#!/usr/bin/env python3
"""START TOLERANCE (2026-12-27, the user's choice), ON THE PI: a tighter goal tolerance for the FIRST 2 goals.
Why: in open space one X2 scan clears only ~1 m round the rover (SLAM min_pass_through 2), so the only frontier
sits ~0.3-0.4 m away, inside xy_goal_tolerance 0.4: "reached" at once, the rover never moves, SLAM never adds a
second scan (needs 0.2 m / 0.2 rad) -> stuck (runs 1-2, 27 Dec). With 0.15 m the rover has to drive/turn to the
first goals, SLAM adds scans, and real frontiers appear.
How: sets controller_server's general_goal_checker.xy_goal_tolerance (a live Nav2 parameter) to START_TOL
(default 0.15) as soon as Nav2 is configured (before the first goal), counts the goals Nav2 finishes
(/navigate_to_pose status: succeeded, canceled or aborted), and after START_GOALS (default 2) puts the
value it read back (0.4) and exits. On SIGTERM / Ctrl-C while tight it also puts the value back.
Nothing else changes: explorer, Nav2 parameter file and behaviour tree untouched.
Started by explore_start.sh (logs/start_tolerance.pid, START_TOL=0 skips it), stopped by explore_stop.sh."""
import os
import signal
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from rcl_interfaces.srv import GetParameters, SetParameters
from rcl_interfaces.msg import Parameter, ParameterValue, ParameterType
from action_msgs.msg import GoalStatus, GoalStatusArray

PARAM = 'general_goal_checker.xy_goal_tolerance'
DONE = (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED)


class StartTolerance(Node):
    def __init__(self):
        super().__init__('start_tolerance')
        self.tight = float(os.environ.get('START_TOL', '0.15'))
        self.n_goals = int(os.environ.get('START_GOALS', '2'))
        self.normal = None
        self.state = 'wait'                      # wait -> setting -> tight -> restoring -> done
        self.finished = set()
        self.exit = False
        self.pending = None                      # (sent at, state to fall back to): a lost request is retried
        self.tight_ns = None                     # when 0.15 was set: only goals accepted after it count
        self.get_cli = self.create_client(GetParameters, '/controller_server/get_parameters')
        self.set_cli = self.create_client(SetParameters, '/controller_server/set_parameters')
        qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(GoalStatusArray, '/navigate_to_pose/_action/status', self.on_status, qos)
        self.create_timer(1.0, self.tick)
        self.get_logger().info(f'waiting for Nav2: first {self.n_goals} goals with {PARAM} = {self.tight}')

    def tick(self):
        # 2026-12-27 real run 1: the first request was lost at start-up (discovery server busy) and the helper
        # waited for its reply for ever. Now: no reply in 3 s -> back to the previous step and send again.
        if self.pending and time.monotonic() - self.pending[0] > 3.0:
            self.get_logger().warn(f'no reply in 3 s ({self.state}) - sending again')
            self.state, self.pending = self.pending[1], None
            if self.state == 'tight' and len(self.finished) >= self.n_goals:
                self.put(self.normal, 'done')
            return
        if self.state != 'wait' or not self.get_cli.service_is_ready():
            return
        self.state = 'reading'
        self.pending = (time.monotonic(), 'wait')
        self.get_cli.call_async(GetParameters.Request(names=[PARAM])).add_done_callback(self.on_get)

    def on_get(self, fut):
        if self.state != 'reading':
            return                               # a late reply after a retry
        self.pending = None
        v = fut.result().values[0] if fut.result() and fut.result().values else None
        if v is None or v.type != ParameterType.PARAMETER_DOUBLE:   # not declared yet (Nav2 not configured)
            self.state = 'wait'
            return
        if self.normal is None:                  # keep the first value read (a re-read may see our own 0.15)
            self.normal = v.double_value if abs(v.double_value - self.tight) > 1e-6 else 0.4
        self.put(self.tight, 'tight')

    def put(self, value, next_state):
        self.state = 'setting'
        self.pending = (time.monotonic(), 'wait' if next_state == 'tight' else 'tight')
        p = Parameter(name=PARAM, value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=value))
        fut = self.set_cli.call_async(SetParameters.Request(parameters=[p]))
        fut.add_done_callback(lambda f: self.on_set(f, value, next_state))

    def on_set(self, fut, value, next_state):
        if self.state != 'setting':
            return                               # a late reply after a retry
        self.pending = None
        ok = fut.result() is not None and all(r.successful for r in fut.result().results)
        if not ok:
            self.get_logger().error(f'setting {PARAM} = {value} FAILED')
            self.state = 'wait' if next_state == 'tight' else 'tight'
            return
        self.state = next_state
        if next_state == 'tight':
            if self.tight_ns is None:
                self.tight_ns = self.get_clock().now().nanoseconds - 500_000_000
            self.get_logger().info(f'{PARAM} = {value} (was {self.normal}) for the first {self.n_goals} goals')
        else:
            self.get_logger().info(f'{len(self.finished)} goals done: {PARAM} back to {value}')
            self.exit = True

    def on_status(self, msg):
        if self.state != 'tight':
            return
        for s in msg.status_list:
            gid = bytes(s.goal_info.goal_id.uuid)
            st = s.goal_info.stamp.sec * 1_000_000_000 + s.goal_info.stamp.nanosec
            if st < self.tight_ns:
                continue                         # accepted before the tight value was set
            if s.status in DONE and gid not in self.finished:
                self.finished.add(gid)
                self.get_logger().info(f'goal {len(self.finished)} of {self.n_goals} done (status {s.status})')
        if len(self.finished) >= self.n_goals:
            self.put(self.normal, 'done')

    def restore_now(self):
        """On a stop while tight: put the normal value back (best effort, 3 s)."""
        if self.normal is None or self.state not in ('tight', 'setting'):
            return
        p = Parameter(name=PARAM, value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE,
                                                        double_value=self.normal))
        fut = self.set_cli.call_async(SetParameters.Request(parameters=[p]))
        rclpy.spin_until_future_complete(self, fut, timeout_sec=3.0)
        self.get_logger().info(f'stopped: {PARAM} back to {self.normal}')


def main():
    rclpy.init()
    n = StartTolerance()
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    try:
        while rclpy.ok() and not n.exit and not stop:
            rclpy.spin_once(n, timeout_sec=0.5)
    except KeyboardInterrupt:
        stop.append(1)
    if stop:
        n.restore_now()
    n.destroy_node()
    rclpy.try_shutdown()
    sys.exit(0)


if __name__ == '__main__':
    main()
