#!/usr/bin/env python3
"""START-UP TURN (2026-12-23), ON THE PI, run by explore_start.sh once SLAM + Nav2 are active.
Why: with the rover still, SLAM keeps ONE scan (it adds the next only after 0.2 m / 0.2 rad). In open space
that scan clears a closed disc ~1 m across, whose only frontier is a ring centred on the rover itself ->
inside Nav2's goal tolerance (0.4 m) -> "reached" without moving -> the rover never moves (runs 22 Dec 15:22,
23 Dec 10:54 / 11:00). One turn in place gives SLAM a scan every 0.2 rad, the ring breaks into real
frontiers and exploration starts normally.
How (no change to the explorer, Nav2 or SLAM):
  1 pause the explorer through its own manual-override input: /manual_override (Bool true) heartbeats at
    5 Hz -> explore_coordinator cancels its goal and sends none while they arrive
  2 Nav2's own Spin behaviour (behavior_server /spin: collision-checked against the local costmap, the same
    spin the recovery tree uses, max 0.6 rad/s) by TURN_DEG (default 360)
  3 stop the heartbeats + one Bool false -> the coordinator resumes at once
Never blocks the run: if the action server is missing or the spin fails, it logs it and exits 0.
Usage: start_turn.py [TURN_DEG]"""
import math
import sys
import threading
import time

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from builtin_interfaces.msg import Duration
from nav2_msgs.action import Spin
from std_msgs.msg import Bool

TURN_DEG = float(sys.argv[1]) if len(sys.argv) > 1 else 360.0


def log(msg):
    print('%s start_turn: %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


def main():
    rclpy.init()
    node = Node('start_turn')
    pub = node.create_publisher(Bool, '/manual_override', 10)
    client = ActionClient(node, Spin, '/spin')
    stop = threading.Event()

    def heartbeat():
        while not stop.is_set():
            pub.publish(Bool(data=True))
            time.sleep(0.2)

    ex = rclpy.executors.SingleThreadedExecutor()
    ex.add_node(node)
    threading.Thread(target=ex.spin, daemon=True).start()
    hb = threading.Thread(target=heartbeat, daemon=True)
    try:
        if not client.wait_for_server(timeout_sec=20.0):
            log('Nav2 /spin action not available - skipped (the explorer runs as before)')
            return
        hb.start()
        time.sleep(1.5)                      # coordinator sees the pause and cancels any goal
        log('explorer paused; turning %.0f deg in place (Nav2 spin, collision-checked)' % TURN_DEG)
        goal = Spin.Goal()
        goal.target_yaw = math.radians(TURN_DEG)
        goal.time_allowance = Duration(sec=int(TURN_DEG / 360.0 * 40) + 10)
        t0 = time.time()
        gf = client.send_goal_async(goal)
        while not gf.done() and time.time() - t0 < 10:
            time.sleep(0.1)
        if not gf.done() or not gf.result().accepted:
            log('spin goal not accepted - skipped')
            return
        rf = gf.result().get_result_async()
        while not rf.done() and time.time() - t0 < goal.time_allowance.sec + 10:
            time.sleep(0.1)
        if not rf.done():
            log('no spin result after %.0f s - continuing' % (time.time() - t0))
        else:
            res = rf.result()
            ok = res.status == 4                 # GoalStatus.STATUS_SUCCEEDED
            log('turn %s in %.1f s (status %d)' % ('done' if ok else 'NOT completed (blocked or aborted)',
                                                  time.time() - t0, res.status))
    finally:
        stop.set()
        time.sleep(0.3)
        for _ in range(3):                   # Bool false = "manual drive said goodbye": resume at once
            pub.publish(Bool(data=False))
            time.sleep(0.1)
        log('explorer released')
        ex.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
