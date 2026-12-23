#!/usr/bin/env python3
"""DEPLOY MANAGER, LAPTOP SIDE (2026-12-23), used by comm_monitor.py once a second with the warning level.
The user's relay-deployment procedure:
  1 level DEPLOY (map age > 7 s)      -> HOLD: the rover stops (deploy_hold.py on the Pi pauses the explorer)
  2 hold CHECK_S (10 s), keep measuring (the relay on the Pi still sends a map every 3 s)
  3 after 10 s: level OK or WATCH     -> RESUME, exploration continues (no relay needed)
               anything worse         -> "DEPLOY RELAY NOW": place node1 (Pi Zero, 192.168.123.3) at the
                                         rover by hand and power it on. The rover waits, stopped.
  4 relay waiting: node1 answers ping AND level OK or WATCH for GOOD_S (3 s) in a row -> RESUME
Sends /rover/hold_cmd (String JSON) twice a second; the Pi holds by itself if these stop for 7 s.
Reads /rover/hold_status (the Pi's confirmation). No ROS -> it says so and does nothing."""
import json
import subprocess
import threading
import time

CHECK_S, GOOD_S = 10.0, 3
RELAY_IP, RELAY_NAME = '192.168.123.3', 'node1 (Pi Zero relay, 192.168.123.3)'
GOOD_LEVELS = ('OK', 'WATCH')


class DeployManager:
    def __init__(self):
        self.state, self.t0, self.good = 'RUN', None, 0
        self.hold, self.why = False, ''
        self.relay_up, self.relay_seen_once, self.last_remind = False, False, 0.0
        self.pi = None                       # last /rover/hold_status
        self.pi_t = 0.0
        self.confirmed = False               # the Pi reported HELD for this hold
        self.ok = False
        try:
            import rclpy
            from rclpy.node import Node
            from rclpy.qos import QoSProfile, ReliabilityPolicy
            from rclpy.signals import SignalHandlerOptions
            from std_msgs.msg import String
            self._String = String
            rclpy.init(signal_handler_options=SignalHandlerOptions.NO)   # keep comm_monitor's Ctrl+C
            self.node = Node('deploy_manager')
            be = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
            self.pub = self.node.create_publisher(String, '/rover/hold_cmd', be)
            self.node.create_subscription(String, '/rover/hold_status', self._on_status, be)
            self.node.create_timer(0.5, self._send)
            self.ex = rclpy.executors.SingleThreadedExecutor()
            self.ex.add_node(self.node)
            self.th = threading.Thread(target=self.ex.spin, daemon=True)
            self.th.start()
            self._rclpy = rclpy
            self.ok = True
        except Exception as e:                # noqa: BLE001 - the monitor must run without it
            self.err = str(e)

    # ---- ROS
    def _send(self):
        self.pub.publish(self._String(data=json.dumps({'hold': self.hold, 'why': self.why, 't': time.time()})))

    def _on_status(self, msg):
        try:
            self.pi, self.pi_t = json.loads(msg.data), time.time()
        except ValueError:
            pass

    def close(self):
        if not self.ok:
            return
        for _ in range(3):                    # disarm the Pi side: a closed monitor must not freeze a run
            self.pub.publish(self._String(data=json.dumps({'hold': False, 'bye': True, 't': time.time()})))
            time.sleep(0.1)
        self.ex.shutdown(timeout_sec=2)       # stop the spin thread before Python exits (else: core dump)
        self.th.join(timeout=2)
        self.node.destroy_node()
        self._rclpy.try_shutdown()

    # ---- relay check (ping in a thread, never blocks the 1 s loop)
    def _ping(self):
        try:
            self.relay_up = subprocess.run(['ping', '-c1', '-W1', RELAY_IP], capture_output=True,
                                           timeout=3).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            self.relay_up = False

    def pi_text(self):
        if not self.pi or time.time() - self.pi_t > 5:
            return 'rover: no confirmation yet'
        return 'rover: %s' % ('HELD %.0f s' % self.pi['since_s'] if self.pi['held'] else 'moving')

    # ---- once a second
    def update(self, level, row, now, n):
        """Returns (messages, short tag for the 1 s line)."""
        msgs = []
        if not self.ok:
            if n == 0:
                msgs.append(('WARNING', 'deploy manager OFF (no ROS: %s): DEPLOY will NOT stop the rover' % self.err))
            return msgs, ''
        if n % 2 == 0 and self.state == 'WAIT_RELAY':
            threading.Thread(target=self._ping, daemon=True).start()
        q = '-' if row.get('q') is None else '%.2f' % row['q']
        age = '-' if row.get('map_age_s') is None else '%.1f s' % row['map_age_s']
        if self.state == 'RUN':
            if level == 'DEPLOY':
                self.state, self.t0, self.hold = 'CHECK', now, True
                self.why = 'DEPLOY check %.0f s' % CHECK_S
                msgs.append(('DEPLOY', '>>> HOLD: DEPLOY (map age %s) - rover stops, checking the link for %.0f s'
                             % (age, CHECK_S)))
        elif self.state == 'CHECK':
            if now - self.t0 >= CHECK_S:
                if level in GOOD_LEVELS:
                    self.state, self.hold, self.why = 'RUN', False, ''
                    msgs.append(('OK', '<<< RESUME: link recovered after the %.0f s hold (level %s, Q %s, map age %s)'
                                 ' - exploration continues, no relay' % (CHECK_S, level, q, age)))
                else:
                    self.state, self.t0, self.good, self.why = 'WAIT_RELAY', now, 0, 'waiting for the relay'
                    self.last_remind = now
                    msgs.append(('DEPLOY', '!!! DEPLOY RELAY NOW: still %s after %.0f s (Q %s, map age %s). Place %s '
                                 'at the rover and power it on. The rover waits, stopped.'
                                 % (level, CHECK_S, q, age, RELAY_NAME)))
        elif self.state == 'WAIT_RELAY':
            if self.relay_up and not self.relay_seen_once:
                self.relay_seen_once = True
                msgs.append(('WATCH', 'relay %s is in the mesh (answers ping); waiting for a good link (%s for %d s)'
                             % (RELAY_NAME.split()[0], '/'.join(GOOD_LEVELS), GOOD_S)))
            self.good = self.good + 1 if (self.relay_up and level in GOOD_LEVELS) else 0
            if self.good >= GOOD_S:
                self.state, self.hold, self.why = 'RUN', False, ''
                msgs.append(('OK', '<<< RESUME: relay in place, link %s (Q %s, map age %s) after %.0f s waiting'
                             ' - exploration continues' % (level, q, age, now - self.t0)))
            elif now - self.last_remind >= 15:
                self.last_remind = now
                msgs.append(('DEPLOY', '... still waiting for the relay: %s, level %s, %s'
                             % ('node1 in the mesh' if self.relay_up else 'node1 NOT in the mesh yet', level,
                                self.pi_text())))
        if self.state == 'RUN':
            self.confirmed = False
            return msgs, ''
        if not self.confirmed and self.pi and self.pi.get('held') and time.time() - self.pi_t < 3:
            self.confirmed = True
            msgs.append(('WATCH', 'rover confirmed: HELD (%s)' % self.pi.get('reason', '')))
        tag = 'HOLD %2.0fs' % (now - self.t0) if self.state == 'CHECK' else 'WAIT RELAY'
        return msgs, tag
