#!/usr/bin/env python3
"""ROVER SUPERVISOR (Pi, 2026-12-21): laptop control over ROS topics, no ssh. Runs from boot as the systemd
service rover-supervisor.service (install_supervisor.sh); the laptop side is rover_teleop.py.

Network: owns the Fast DDS discovery server ON THE PI (server_up.sh) on the mesh address (bat0
192.168.123.x) when the mesh is up, else on the Wi-Fi address (hotspot). The rover stack it starts joins
the same graph (explore_start.sh / mapping_start.sh --mesh | --server), so the laptop sees every topic.
When the address changes (mesh started or stopped) it exits; systemd restarts it on the new address.

Topics (domain 34):
  /rover/cmd     std_msgs/String  in   JSON {"id", "cmd", "t" (laptop clock), ...}:
                   explore {"minutes": 6}  -> MINUTES=N explore_start.sh --mesh|--server   (only when idle)
                   mapping                 -> mapping_start.sh --mesh|--server             (only when idle)
                   stop {"name": "x"} | {"nosave": true} -> explore_stop.sh / mapping_stop.sh (always)
                   ping                    -> only sets the clock and answers
                 Every command first sets the Pi clock from "t" when it is off by > 2 s.
  /rover/drive   geometry_msgs/TwistStamped in  hand driving, forwarded to /cmd_vel ONLY while MAPPING
                   (never during exploration: no takeover). Limited to |v| <= 0.3 m/s, |w| <= 1.2 rad/s.
                   Nothing for 0.5 s -> one zero command (the bridge and the ESP32 also stop by themselves).
  /rover/status  std_msgs/String  out  JSON once a second (latched): state idle|mapping|exploring, busy
                   (starting / stopping), network, run time, goals / reached / gave up / FAULTs, last event,
                   load, temperature, Wi-Fi signal, the last command's answer.
Logs: logs/supervisor.log (this node), logs/supervisor_action.log (output of the scripts it runs)."""
import json
import os
import re
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, 'logs')
os.makedirs(LOGS, exist_ok=True)
V_MAX, W_MAX, DRIVE_TIMEOUT = 0.3, 1.2, 0.5


def log(msg):
    print(time.strftime('%H:%M:%S ') + msg, flush=True)


def read(path, default=''):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


def ip_of(dev, prefix=''):
    out = subprocess.run(['ip', '-4', '-o', 'addr', 'show', dev], capture_output=True, text=True).stdout
    for m in re.finditer(r'inet (\d+\.\d+\.\d+\.\d+)', out):
        if m.group(1).startswith(prefix):
            return m.group(1)
    return None


def network():
    """(mode, address): the mesh when bat0 has its address, else the hotspot (Wi-Fi), else (None, None)."""
    a = ip_of('bat0', '192.168.123.')
    if a:
        return 'mesh', a
    a = ip_of('wlan0')
    return ('server', a) if a else (None, None)


# ---- network + discovery server, before rclpy reads the environment ----
MODE, ADDR = network()
while ADDR is None:
    time.sleep(2.0)
    MODE, ADDR = network()
r = subprocess.run(['bash', '-c', 'source %s/server_up.sh %s; [ $SERVER_OK = 1 ]' % (HERE, MODE)],
                   capture_output=True, text=True)
log('network %s %s | %s' % (MODE, ADDR, r.stdout.strip().replace('\n', ' | ')))
if r.returncode != 0:
    log('discovery server not up - exiting (systemd retries)')
    sys.exit(2)
for k in ('ROS_AUTOMATIC_DISCOVERY_RANGE', 'ROS_STATIC_PEERS', 'ROS_LOCALHOST_ONLY',
          'FASTRTPS_DEFAULT_PROFILES_FILE'):
    os.environ.pop(k, None)
os.environ.update(ROS_DOMAIN_ID='34', RMW_IMPLEMENTATION='rmw_fastrtps_cpp',
                  ROS_DISCOVERY_SERVER='%s:11811' % ADDR)
with open(os.path.join(LOGS, 'supervisor.pid'), 'w') as f:
    f.write(str(os.getpid()))

import rclpy                                                      # noqa: E402
from rclpy.node import Node                                       # noqa: E402
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy  # noqa: E402
from geometry_msgs.msg import TwistStamped                        # noqa: E402
from std_msgs.msg import String                                   # noqa: E402

# child scripts set their own ROS environment (env.sh); give them a clean one
CHILD_ENV = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_', 'FASTRTPS_', 'RMW_'))}


def cmdlines():
    out = []
    for p in os.listdir('/proc'):
        if p.isdigit():
            out.append(read('/proc/%s/cmdline' % p).replace('\0', ' '))
    return out


def tail(path, n=400):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - n))
            return f.read().decode(errors='replace')
    except OSError:
        return ''


class Supervisor(Node):
    def __init__(self):
        super().__init__('rover_supervisor')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.status_pub = self.create_publisher(String, '/rover/status', latched)
        self.cmd_vel_pub = self.create_publisher(TwistStamped, 'cmd_vel', 10)
        self.create_subscription(String, '/rover/cmd', self.on_cmd, 10)
        self.create_subscription(TwistStamped, '/rover/drive', self.on_drive,
                                 QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        self.create_timer(0.1, self.drive_watchdog)
        self.create_timer(1.0, self.publish_status)
        self.create_timer(3.0, self.check_network)
        self.action = None            # (label, Popen) of the script running now
        self.last_cmd = {}
        self.drive = (0.0, 0.0)
        self.drive_t = 0.0
        self.run = json.loads(read(os.path.join(LOGS, 'supervisor_run.json'), '{}') or '{}')
        self.log_pos, self.counts, self.last_event = 0, {}, ''
        self.wifi, self.wifi_t = None, 0.0
        self.state_cache, self.state_t = 'idle', 0.0
        log('ready: /rover/cmd, /rover/drive -> cmd_vel (mapping only), /rover/status')

    # ---------------- commands ----------------
    def state(self, fresh=False):
        """idle | mapping | exploring, from the processes that run (cached 1 s)"""
        if fresh or time.time() - self.state_t > 1.0:
            cl = cmdlines()
            self.state_cache = ('exploring' if any('nav2_container' in c for c in cl) else
                                'mapping' if any('lib/slam_toolbox/' in c for c in cl) else 'idle')
            self.state_t = time.time()
        return self.state_cache

    def busy(self):
        if self.action and self.action[1].poll() is None:
            return self.action[0]
        return ''

    def answer(self, c, ok, msg):
        self.last_cmd = {'id': c.get('id'), 'cmd': c.get('cmd'), 'ok': ok, 'msg': msg, 't': time.time()}
        log('cmd %s %s: %s' % (c.get('cmd'), 'OK' if ok else 'REFUSED', msg))
        self.publish_status()

    def set_clock(self, t):
        if t and abs(time.time() - float(t)) > 2.0:
            off = time.time() - float(t)
            subprocess.run(['sudo', '-n', 'date', '-s', '@%.3f' % float(t)], capture_output=True)
            log('clock set from the laptop (was off by %.0f s)' % off)

    def start_script(self, label, cmd, extra_env=None):
        env = dict(CHILD_ENV, **(extra_env or {}))
        out = open(os.path.join(LOGS, 'supervisor_action.log'), 'a')
        out.write('\n==== %s %s: %s\n' % (time.strftime('%F %T'), label, cmd))
        out.flush()
        p = subprocess.Popen(['bash', '-c', cmd], cwd=HERE, env=env, stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        self.action = (label, p)

    def on_cmd(self, msg):
        try:
            c = json.loads(msg.data)
        except ValueError:
            c = {'cmd': msg.data.strip()}
        self.set_clock(c.get('t'))
        cmd, st, busy = c.get('cmd', ''), self.state(fresh=True), self.busy()
        flag = '--mesh' if MODE == 'mesh' else '--server'
        if cmd == 'ping':
            return self.answer(c, True, 'pong (%s, %s)' % (st, busy or 'not busy'))
        if cmd in ('explore', 'mapping'):
            if busy or st != 'idle':
                return self.answer(c, False, 'not idle (%s %s) - stop first' % (st, busy))
            if cmd == 'explore':
                minutes = int(c.get('minutes', 6))
                self.start_script('starting exploration', './explore_start.sh %s' % flag,
                                  {'MINUTES': str(minutes)})
                self.run = {'kind': 'explore', 'started': time.time(), 'minutes': minutes}
            else:
                self.start_script('starting mapping', './mapping_start.sh %s' % flag)
                self.run = {'kind': 'mapping', 'started': time.time(), 'minutes': 0}
            with open(os.path.join(LOGS, 'supervisor_run.json'), 'w') as f:
                json.dump(self.run, f)
            self.log_pos, self.counts, self.last_event = 0, {}, ''
            return self.answer(c, True, '%s started (%s)' % (cmd, MODE))
        if cmd == 'stop':
            if busy.startswith('stopping'):
                return self.answer(c, False, 'already stopping')
            if busy.startswith('starting'):                   # stop a start half-way: kill it first
                os.killpg(self.action[1].pid, signal.SIGTERM)
                time.sleep(1.0)
            kind = self.run.get('kind') if st == 'idle' else ('explore' if st == 'exploring' else 'mapping')
            if st == 'idle' and not busy:
                return self.answer(c, False, 'nothing running')
            name = '--nosave' if c.get('nosave') else re.sub(r'[^A-Za-z0-9_.-]', '_', c.get('name') or '')
            script = './explore_stop.sh' if kind == 'explore' else './mapping_stop.sh'
            self.start_script('stopping', '%s %s' % (script, name))
            self.drive = (0.0, 0.0)
            return self.answer(c, True, 'stopping %s %s' % (kind, name or '(auto name)'))
        return self.answer(c, False, 'unknown command %r' % cmd)

    # ---------------- hand driving (mapping only) ----------------
    def on_drive(self, msg):
        if self.state() != 'mapping' or self.busy():
            return
        v = max(-V_MAX, min(V_MAX, msg.twist.linear.x))
        w = max(-W_MAX, min(W_MAX, msg.twist.angular.z))
        self.send(v, w)
        self.drive_t = time.time()

    def send(self, v, w):
        m = TwistStamped()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id = 'base_footprint'
        m.twist.linear.x, m.twist.angular.z = v, w
        self.cmd_vel_pub.publish(m)
        self.drive = (v, w)

    def drive_watchdog(self):
        if self.drive != (0.0, 0.0) and time.time() - self.drive_t > DRIVE_TIMEOUT:
            self.send(0.0, 0.0)

    # ---------------- status ----------------
    def scan_explore_log(self):
        path = os.path.join(LOGS, 'explore_last.log')
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size < self.log_pos:
            self.log_pos, self.counts = 0, {}
        with open(path, errors='replace') as f:
            f.seek(self.log_pos)
            chunk = f.read()
            self.log_pos = f.tell()
        keys = {'goals': 'Sending goal', 'reached': 'Reached the goal!', 'gave_up': 'gave up',
                'faults': 'FAULT'}
        for line in chunk.splitlines():
            for k, s in keys.items():
                if s in line:
                    self.counts[k] = self.counts.get(k, 0) + 1
            if re.search(r'Sending goal|Reached the goal!|gave up|FAULT|explored on the way|No progress', line):
                self.last_event = re.sub(r'^.*?\]: ', '', line)[:100]

    def publish_status(self):
        st, busy = self.state(fresh=True), self.busy()
        if st == 'exploring' or (busy and self.run.get('kind') == 'explore'):
            self.scan_explore_log()
        if time.time() - self.wifi_t > 5.0:
            if MODE == 'mesh':                # IBSS gives no signal: BATMAN link quality TQ (0-255) instead
                out = subprocess.run(['sudo', '-n', 'batctl', 'o'], capture_output=True, text=True).stdout
                tq = [int(x) for x in re.findall(r'^\s*\*.*?\(\s*(\d+)\)', out, re.M)]
                self.wifi = 'TQ %d/255' % max(tq) if tq else 'TQ -'
            else:
                out = subprocess.run(['iw', 'dev', 'wlan0', 'link'], capture_output=True, text=True).stdout
                m = re.search(r'signal:\s*(-?\d+)', out)
                self.wifi = '%s dBm' % m.group(1) if m else 'not connected'
            self.wifi_t = time.time()
        act = tail(os.path.join(LOGS, 'supervisor_action.log')).strip().splitlines()
        s = {'t': time.time(), 'state': st, 'busy': busy, 'net': 'mesh' if MODE == 'mesh' else 'hotspot',
             'addr': ADDR, 'run': self.run,
             'elapsed': round(time.time() - self.run['started']) if self.run.get('started') and
             (st != 'idle' or busy) else 0,
             'counts': self.counts, 'last_event': self.last_event,
             'action_line': act[-1][:100] if act else '',
             'load': float(read('/proc/loadavg', '0').split()[0]),
             'temp': int(read('/sys/class/thermal/thermal_zone0/temp', '0') or 0) / 1000.0,
             'link': self.wifi, 'drive': self.drive, 'cmd': self.last_cmd}
        self.status_pub.publish(String(data=json.dumps(s)))

    def check_network(self):
        mode, addr = network()
        if addr != ADDR and not self.busy():
            log('network changed %s %s -> %s %s: restarting on the new address' % (MODE, ADDR, mode, addr))
            os._exit(3)                       # systemd restarts it; started scripts run on (own sessions)


def main():
    import rclpy.executors                    # noqa: F401
    rclpy.init()
    node = Supervisor()
    from rclpy.experimental import EventsExecutor
    ex = EventsExecutor()
    ex.add_node(node)
    try:
        ex.spin()
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass                                  # Ctrl+C / systemctl stop
    finally:
        ex.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
