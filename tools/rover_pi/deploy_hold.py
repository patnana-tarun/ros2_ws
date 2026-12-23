#!/usr/bin/env python3
"""DEPLOY HOLD, ROVER SIDE (Pi, 2026-12-23). Started by explore_start.sh (mesh), stopped by explore_stop.sh.
Holds the rover still while the laptop asks for it (relay-deployment check), and by itself on a lost link.

  in   /rover/hold_cmd     std_msgs/String JSON {"hold": bool, "why": str, "t": laptop time, "bye": bool}
                           sent by the laptop (deploy_manager.py in comm_monitor.py) twice a second
  out  /manual_override    std_msgs/Bool  true at 5 Hz while held = explore_coordinator's own pause input
                           (cancels its Nav2 goal -> the rover stops; no new goals). On release: false x3 =
                           resume at once. The explorer code is unchanged.
  out  /rover/hold_status  std_msgs/String JSON once a second {"held", "reason", "since_s", "armed"}

Rules
  - armed by the first laptop message (no laptop manager running = this node does nothing); "bye" disarms
  - held = the laptop says hold, OR no laptop message for LOST_S (7 s): the laptop's HOLD cannot cross a dead
    link, so the rover stops by itself
  - after a lost link it resumes only once laptop messages have arrived again for REGAIN_S (3 s) and the
    laptop says hold = false (the laptop runs the 10 s check / relay wait itself)"""
import json
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String

LOST_S, REGAIN_S = 7.0, 3.0


def log(msg):
    print('%s deploy_hold: %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


class DeployHold(Node):
    def __init__(self):
        super().__init__('deploy_hold')
        be = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.create_subscription(String, '/rover/hold_cmd', self.on_cmd, be)
        self.override = self.create_publisher(Bool, '/manual_override', 10)
        self.status = self.create_publisher(String, '/rover/hold_status', be)
        self.armed = False
        self.last_rx = None                  # monotonic time of the last laptop message
        self.regain_t = None                 # first message after a lost link
        self.lost = False
        self.laptop_hold, self.why = False, ''
        self.held, self.reason, self.held_t = False, '', None
        self.create_timer(0.2, self.tick)
        self.create_timer(1.0, self.report)
        log('up: waiting for the laptop (/rover/hold_cmd); lost link = no message for %.0f s' % LOST_S)

    def on_cmd(self, msg):
        try:
            d = json.loads(msg.data)
        except ValueError:
            return
        now = time.monotonic()
        if d.get('bye'):
            if self.armed:
                log('laptop said bye: disarmed')
            self.armed, self.laptop_hold, self.lost, self.regain_t = False, False, False, None
            return
        if not self.armed:
            log('armed (laptop manager running)')
        self.armed = True
        if self.lost and self.regain_t is None:
            self.regain_t = now
        self.last_rx = now
        self.laptop_hold, self.why = bool(d.get('hold')), str(d.get('why', ''))

    def tick(self):
        now = time.monotonic()
        if self.armed and self.last_rx is not None:
            if now - self.last_rx > LOST_S:
                if not self.lost:
                    log('no laptop message for %.0f s: LOST LINK -> rover holds by itself' % (now - self.last_rx))
                self.lost, self.regain_t = True, None
            elif self.lost and self.regain_t is not None and now - self.regain_t >= REGAIN_S:
                log('laptop messages back for %.0f s: lost-link hold ends (laptop decides now)' % REGAIN_S)
                self.lost, self.regain_t = False, None
        want = self.armed and (self.lost or self.laptop_hold)
        reason = ('lost link (no laptop message)' if self.lost else 'laptop: ' + self.why) if want else ''
        if want:
            self.override.publish(Bool(data=True))
            if not self.held or reason != self.reason:
                log('HOLD - %s' % reason)
            if not self.held:
                self.held_t = now
        elif self.held:
            for _ in range(3):               # "manual drive said goodbye": the coordinator resumes at once
                self.override.publish(Bool(data=False))
            log('RELEASED after %.0f s: exploration continues' % (now - self.held_t))
        self.held, self.reason = want, reason

    def report(self):
        self.status.publish(String(data=json.dumps({
            'held': self.held, 'reason': self.reason, 'armed': self.armed,
            'since_s': round(time.monotonic() - self.held_t, 1) if self.held else 0.0})))


def main():
    rclpy.init()
    node = DeployHold()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        if node.held:
            for _ in range(3):
                node.override.publish(Bool(data=False))
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
