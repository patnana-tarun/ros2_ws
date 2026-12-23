#!/usr/bin/env python3
"""START-UP MOVE (2026-12-23), ON THE PI, run by explore_start.sh once SLAM + Nav2 are active.
Why: with the rover still, SLAM keeps ONE scan (it adds the next only after 0.2 m / 0.2 rad). In open space
that scan clears a closed disc ~1 m across whose only frontier is a ring centred on the rover itself ->
inside Nav2's goal tolerance (0.4 m) -> "reached" without moving -> the rover never moves (runs 22 Dec 15:22,
23 Dec 10:54 / 11:00). A short straight move gives SLAM a new scan every 0.2 m and puts the rover away from
the centre of what it has mapped, so the first frontier is a real goal.
How (no change to the explorer, Nav2 or SLAM; no spin, by the user's choice):
  1 pause the explorer through its own manual-override input: /manual_override (Bool true) at 5 Hz ->
    explore_coordinator cancels its goal and sends none while they arrive
  2 Nav2 DriveOnHeading forward DIST m at 0.15 m/s (behavior_server: collision-checked against the local
    costmap); if it is refused or blocked: Nav2 BackUp DIST m instead (also collision-checked)
  3 stop the heartbeats + Bool false -> the coordinator resumes at once
Never blocks the run: missing action servers or a failed move are logged and it exits 0.
Usage: start_move.py [DIST_M]      (default 0.6)"""
import sys
import threading
import time

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from builtin_interfaces.msg import Duration
from nav2_msgs.action import BackUp, DriveOnHeading
from std_msgs.msg import Bool

DIST = float(sys.argv[1]) if len(sys.argv) > 1 else 0.6
SPEED = 0.15


def log(msg):
    print('%s start_move: %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


def run(client, kind, dist):
    """One Nav2 behaviour; returns True if it succeeded."""
    if not client.wait_for_server(timeout_sec=10.0):
        log('%s action not available' % kind)
        return False
    goal = (DriveOnHeading if kind == 'forward' else BackUp).Goal()
    goal.target.x = dist                   # both take a positive distance (BackUp drives it backwards)
    goal.speed = SPEED
    goal.time_allowance = Duration(sec=int(dist / SPEED * 2) + 5)
    t0 = time.time()
    gf = client.send_goal_async(goal)
    while not gf.done() and time.time() - t0 < 10:
        time.sleep(0.1)
    if not gf.done() or not gf.result().accepted:
        log('%s %.2f m: goal not accepted' % (kind, dist))
        return False
    rf = gf.result().get_result_async()
    while not rf.done() and time.time() - t0 < goal.time_allowance.sec + 10:
        time.sleep(0.1)
    ok = rf.done() and rf.result().status == 4     # GoalStatus.STATUS_SUCCEEDED
    log('%s %.2f m: %s in %.1f s' % (kind, dist, 'done' if ok else 'NOT completed (blocked or aborted)',
                                     time.time() - t0))
    return ok


def main():
    rclpy.init()
    node = Node('start_move')
    pub = node.create_publisher(Bool, '/manual_override', 10)
    fwd = ActionClient(node, DriveOnHeading, '/drive_on_heading')
    back = ActionClient(node, BackUp, '/backup')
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
        hb.start()
        time.sleep(1.5)                      # coordinator sees the pause and cancels any goal
        log('explorer paused; straight move %.2f m (Nav2, collision-checked, no spin)' % DIST)
        if not run(fwd, 'forward', DIST):
            log('trying backwards instead')
            run(back, 'backward', DIST)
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
