#!/usr/bin/env python3
"""ROVER TELEOP (LAPTOP, 2026-12-21): control the rover over ROS topics, no ssh. The Pi side is
rover_supervisor.py (systemd service from boot). Works over the mesh and the hotspot.

    ~/ros2_ws/tools/rover_pi/rover_teleop.py              keyboard control (network picked by itself)
    ~/ros2_ws/tools/rover_pi/rover_teleop.py --mesh       Pi at 192.168.123.2 (BATMAN-adv)
    ~/ros2_ws/tools/rover_pi/rover_teleop.py --hotspot    Pi at 10.189.50.79   (or --pi ADDRESS)
One command and exit (scripts, tests):
    rover_teleop.py status | explore [MIN] | mapping | stop [NAME] | stop-nosave | ping

Keys:  1 start mapping   2 start exploration (asks minutes)   3 stop + save map (asks name)
       4 stop, no save   Esc / Ctrl+C quit (the rover keeps doing what it does)
Hand driving, ONLY while mapping (never during exploration):
       w forward  x reverse  a / d forward arc left / right  q / e spin left / right (avoid)
       s or space STOP.  Auto STOP after 8 s without a key; the Pi stops it 0.5 s after the link drops.
Publishes /rover/cmd (JSON with this laptop's clock: the Pi sets its clock from it) and /rover/drive
(10 Hz while driving); shows /rover/status."""
import json
import os
import select
import subprocess
import sys
import termios
import time
import tty

PI_MESH, PI_HOTSPOT = '192.168.123.2', '10.189.50.79'
V, ARC, SPIN, AUTO_STOP = 0.25, 0.5, 1.0, 8.0
KEYS = {'w': (V, 0.0, 'FORWARD'), 'x': (-V, 0.0, 'REVERSE'), 'a': (V, ARC, 'ARC LEFT'),
        'd': (V, -ARC, 'ARC RIGHT'), 'q': (0.0, SPIN, 'SPIN LEFT'), 'e': (0.0, -SPIN, 'SPIN RIGHT'),
        's': (0.0, 0.0, 'STOP'), ' ': (0.0, 0.0, 'STOP')}


def laptop_has(prefix):
    out = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'up'], capture_output=True, text=True).stdout
    return prefix in out


def pick_pi(argv):
    if '--pi' in argv:
        return argv[argv.index('--pi') + 1]
    if '--mesh' in argv:
        return PI_MESH
    if '--hotspot' in argv:
        return PI_HOTSPOT
    return PI_MESH if laptop_has('192.168.123.1/') else PI_HOTSPOT


argv = sys.argv[1:]
PI = pick_pi(argv)
args = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or argv[i - 1] != '--pi')]
for k in ('ROS_AUTOMATIC_DISCOVERY_RANGE', 'ROS_STATIC_PEERS', 'ROS_LOCALHOST_ONLY',
          'FASTRTPS_DEFAULT_PROFILES_FILE'):
    os.environ.pop(k, None)
os.environ.update(ROS_DOMAIN_ID='34', RMW_IMPLEMENTATION='rmw_fastrtps_cpp',
                  ROS_DISCOVERY_SERVER='%s:11811' % PI)

import rclpy                                                      # noqa: E402
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy  # noqa: E402
from geometry_msgs.msg import TwistStamped                        # noqa: E402
from std_msgs.msg import String                                   # noqa: E402


class Link:
    def __init__(self):
        rclpy.init()
        self.n = rclpy.create_node('rover_teleop')
        self.cmd_pub = self.n.create_publisher(String, '/rover/cmd', 10)
        self.drive_pub = self.n.create_publisher(
            TwistStamped, '/rover/drive', QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.status, self.status_t = None, 0.0
        self.n.create_subscription(String, '/rover/status', self.on_status, latched)
        self.next_id = int(time.time() * 1000) % 1000000

    def on_status(self, m):
        try:
            self.status, self.status_t = json.loads(m.data), time.time()
        except ValueError:
            pass

    def spin(self, sec):
        end = time.time() + sec
        while True:
            rclpy.spin_once(self.n, timeout_sec=max(0.0, min(0.05, end - time.time())))
            if time.time() >= end:
                break

    def wait_status(self, sec):
        end = time.time() + sec
        while self.status is None and time.time() < end:
            self.spin(0.1)
        return self.status is not None

    def send(self, cmd, **kw):
        self.next_id += 1
        c = dict(kw, id=self.next_id, cmd=cmd, t=time.time())
        self.cmd_pub.publish(String(data=json.dumps(c)))
        return self.next_id

    def send_and_wait(self, cmd, timeout=8.0, **kw):
        """publish until the Pi answers this id (reliable, but discovery may need a moment)"""
        i = self.send(cmd, **kw)
        end, again = time.time() + timeout, time.time() + 2.0
        while time.time() < end:
            self.spin(0.1)
            c = (self.status or {}).get('cmd') or {}
            if c.get('id') == i:
                return c
            if time.time() > again:                       # not seen yet: send the same id again
                c2 = dict(kw, id=i, cmd=cmd, t=time.time())
                self.cmd_pub.publish(String(data=json.dumps(c2)))
                again = time.time() + 2.0
        return None

    def drive(self, v, w):
        m = TwistStamped()
        m.header.stamp = self.n.get_clock().now().to_msg()
        m.header.frame_id = 'base_footprint'
        m.twist.linear.x, m.twist.angular.z = v, w
        self.drive_pub.publish(m)


def fmt(s, age):
    if s is None:
        return ['waiting for the rover (Pi %s:11811) ...' % PI]
    c = s.get('counts') or {}
    el, mins = int(s.get('elapsed') or 0), (s.get('run') or {}).get('minutes') or 0
    t = '%d:%02d' % (el // 60, el % 60) + (' / %d:00' % mins if mins else '')
    state = s['state'].upper() + (' (%s)' % s['busy'] if s.get('busy') else '')
    link = 'LINK OK' if age < 3 else 'NO STATUS FOR %.0f s' % age
    lines = ['ROVER  %s  %s %s  |  %s' % (link, s.get('net'), s.get('addr'), time.strftime('%H:%M:%S')),
             'state: %-28s run %s' % (state, t if s['state'] != 'idle' or s.get('busy') else '-'),
             'goals %d  reached %d  gave up %d  FAULT %d  |  load %.1f  %.0f C  link %s' % (
                 c.get('goals', 0), c.get('reached', 0), c.get('gave_up', 0), c.get('faults', 0),
                 s.get('load', 0), s.get('temp', 0), s.get('link')),
             'last: %s' % (s.get('last_event') or '-'),
             'pi:   %s' % (s.get('action_line') or '-')]
    cmd = s.get('cmd') or {}
    if cmd:
        lines.append('answer to %s: %s %s' % (cmd.get('cmd'), 'OK' if cmd.get('ok') else 'REFUSED', cmd.get('msg')))
    return lines


def one_shot(L):
    if not L.wait_status(10.0):
        sys.exit('no status from the rover in 10 s (Pi %s:11811; supervisor running? same network?)' % PI)
    a = args[0]
    if a == 'status':
        print('\n'.join(fmt(L.status, time.time() - L.status_t)))
        return
    if a == 'explore':
        r = L.send_and_wait('explore', minutes=int(args[1]) if len(args) > 1 else 6)
    elif a == 'mapping':
        r = L.send_and_wait('mapping')
    elif a == 'stop':
        r = L.send_and_wait('stop', name=args[1] if len(args) > 1 else '')
    elif a == 'stop-nosave':
        r = L.send_and_wait('stop', nosave=True)
    elif a == 'ping':
        r = L.send_and_wait('ping')
    else:
        sys.exit(__doc__)
    print('no answer' if r is None else '%s: %s' % ('OK' if r.get('ok') else 'REFUSED', r.get('msg')))


def ask(old, prompt):
    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
    try:
        return input(prompt).strip()
    finally:
        tty.setcbreak(sys.stdin.fileno())


def interactive(L):
    if not sys.stdin.isatty():
        sys.exit('needs a terminal (or a one-shot command: status | explore N | stop ...)')
    old = termios.tcgetattr(sys.stdin)
    tty.setcbreak(sys.stdin.fileno())
    cmd, last_key, note, last_pub, last_draw = (0.0, 0.0), 0.0, '', 0.0, 0.0
    try:
        while True:
            L.spin(0.02)
            now = time.time()
            if select.select([sys.stdin], [], [], 0)[0]:
                k = sys.stdin.read(1)
                if k in ('\x1b', '\x03'):
                    break
                st = (L.status or {}).get('state')
                if k in KEYS:
                    if st != 'mapping':
                        note = 'drive keys work only while MAPPING (state: %s)' % st
                    else:
                        cmd, last_key, note = KEYS[k][:2], now, KEYS[k][2]
                elif k == '1':
                    note = 'mapping: sent (rover still ~15 s)'
                    L.send('mapping')
                elif k == '2':
                    m = ask(old, '\nexploration minutes [6], 0 = no auto stop, n = cancel: ')
                    if m.lower() != 'n':
                        L.send('explore', minutes=int(m) if m.isdigit() else 6)
                        note = 'exploration: sent - THE ROVER WILL DRIVE BY ITSELF'
                    else:
                        note = 'cancelled'
                elif k == '3':
                    nm = ask(old, '\nmap name [auto]: ')
                    L.send('stop', name=nm)
                    cmd, note = (0.0, 0.0), 'stop + save: sent'
                elif k == '4':
                    L.send('stop', nosave=True)
                    cmd, note = (0.0, 0.0), 'stop without saving: sent'
            if cmd != (0.0, 0.0) and now - last_key > AUTO_STOP:
                cmd, note = (0.0, 0.0), 'auto STOP (no key for %.0f s)' % AUTO_STOP
            if now - last_pub >= 0.1 and (cmd != (0.0, 0.0) or now - last_key < 1.0):
                L.drive(*cmd)
                last_pub = now
            if now - last_draw >= 0.5:
                last_draw = now
                out = fmt(L.status, now - L.status_t if L.status else 0)
                out += ['drive: v %+.2f  w %+.2f   %s' % (cmd[0], cmd[1], note), '',
                        '1 mapping  2 explore  3 stop+save  4 stop no-save  Esc quit | '
                        'drive (mapping): w x a d q e, s/space stop']
                sys.stdout.write('\x1b[H\x1b[2J' + '\r\n'.join(out) + '\r\n')
                sys.stdout.flush()
    finally:
        for _ in range(3):
            L.drive(0.0, 0.0)
            L.spin(0.05)
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
        print('\nquit (the rover keeps its state; stop it with 3/4 or: rover_teleop.py stop)')


def main():
    L = Link()
    try:
        one_shot(L) if args else interactive(L)
    finally:
        L.n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
