#!/usr/bin/env python3
"""ROVER, mesh mode: keep explorer_relay (the mesh sender) alive, with the shortest possible gap.

Why: on 2026-12-25 the sender froze 4 times at long range with big maps (11:51, 12:24, 13:05, 13:26):
the process kept running but sent nothing and left DDS discovery, so the laptop got nothing (only DEPLOY).

Frozen = the sender's process group is alive, but its own heartbeats (/mesh/tf_status 5 Hz,
/mesh/map_status 1 Hz) have not been seen ON THE ROVER for STALE_S seconds. Checked on the rover, so a
weak link alone never triggers it: the rover always sees its own heartbeats while the sender works.
Dead = no live process of the sender's group is left (crashed, or killed): start a new one.

Fast path on a freeze (every second of data counts):
  1. snapshot of the frozen node (threads, sockets, map size) for the report (~0.5 s)
  2. SIGABRT the node: with PYTHONFAULTHANDLER=1 Python prints every thread's stack, then the node ends
  3. SIGKILL whatever is left of the group (no polite SIGINT/SIGTERM waits: a frozen sender ignores them)
  4. start the new sender directly (the same node, parameters and name as explorer_relay.launch.py, without
     the slower ros2 launch layer); then write logs/sender_freeze_<time>.txt with the old sender's stacks,
     the Wi-Fi queue and the routes.
Gap: about 15 s to notice + ~1-2 s to replace + ~3 s until the new sender sends.

2026-12-27 (Pi Zero run 14:11): at a weak link the old 3 s limit replaced a WORKING sender 3 times in 25 s (in 4 of
5 reports its main thread was idle in wait_for_ready_callbacks). The heartbeats are sent by the same DDS thread as
the map (ASYNCHRONOUS mode), so while that thread resends to the far laptop they reach the rover's own watchdog
late too. Each replace needs new discovery over the weak link, so no data reached the laptop for 2.5 min, also
through the Pi Zero. Now: 15 s without a heartbeat; a sender that freezes again within 2 min of the last replace
gets twice as long (up to 60 s); back to 15 s after 2 min of heartbeats. Every heartbeat gap of 2 s or more
is logged with its length (no replace), to see how long the real gaps are.

It touches nothing else (no motion, no SLAM) and exits by itself when logs/relay.pgid is gone
(mapping_stop.sh / explore_stop.sh) or SLAM has stopped. Log: logs/sender_watchdog.log.
"""
import os
import signal
import subprocess
import time

import rclpy
from my_mesh_interfaces.msg import SenderStatus
from nav_msgs.msg import MapMetaData
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, 'logs')
PGID_FILE = os.path.join(LOGS, 'relay.pgid')
RELAY_LOG = os.path.join(LOGS, 'relay.log')
CHECK_S = 0.5           # how often to check
STALE_S = 15.0          # no own heartbeat for this long = frozen (normal: one every 0.2 s); was 3 s until 27 Dec
MAX_STALE_S = 60.0      # ... doubled for a sender that freezes again within REFREEZE_S of the last replace
REFREEZE_S = 120.0      # freeze again within this time = the limit doubles; this long healthy = back to STALE_S
GAP_LOG_S = 2.0         # log heartbeat gaps of at least this length (no replace)
GRACE_S = 30.0          # a new sender must send its first heartbeat within this time (was 8 s)
MAX_GRACE_S = 120.0     # ... doubled after each replace of a sender that never sent, up to this
# 2026-12-27: 8 s was too short while the stack starts (Pi busy, discovery slow): the new sender was "frozen"
# before its first heartbeat was seen, replaced every ~12 s, and each new DDS participant loaded the
# discovery server more (92 % CPU) -> SLAM's lifecycle bond failed. Now the fast 3 s path is used only once the
# sender has been seen sending (the 25 Dec freeze: a working sender that stopped).
DEAD_S = 1.0            # no live process of the group for this long = dead, start a new one
SLAM_GONE_S = 20        # SLAM not running this many checks in a row (10 s) = mapping stopped, exit
SLAM = '^/opt/ros/jazzy/lib/slam_toolbox/'
WS = os.path.expanduser('~/explorer_ws/install/mesh_nodes')
# same as explorer_relay.launch.py: node name, the package's parameter file, use_sim_time false
SENDER_CMD = [os.path.join(WS, 'lib/mesh_nodes/explorer_relay'), '--ros-args', '-r', '__node:=explorer_relay_node',
              '--params-file', os.path.join(WS, 'share/mesh_nodes/config/explorer_relay.yaml'),
              '-p', 'use_sim_time:=false']
# ASYNCHRONOUS: publish() only queues the map; a DDS thread sends it. In the default SYNCHRONOUS mode the
# node's own thread sends the whole 300-600 KB map and waits on the weak link (likely cause of the freezes).
# PYTHONFAULTHANDLER: SIGABRT prints every thread's Python stack (proof of where it is stuck).
SENDER_ENV = {'RMW_FASTRTPS_PUBLICATION_MODE': 'ASYNCHRONOUS', 'PYTHONFAULTHANDLER': '1'}


def log(msg):
    print(time.strftime('%F %T'), msg, flush=True)


def read_pgid():
    try:
        return int(open(PGID_FILE).read().strip())
    except (OSError, ValueError):
        return None


def group_pids(pg):
    """Live processes whose process group is pg (a zombie is already dead, not yet reaped)."""
    pids = []
    for d in os.listdir('/proc'):
        if d.isdigit():
            try:
                f = open('/proc/%s/stat' % d).read().rsplit(')', 1)[1].split()
                if int(f[2]) == pg and f[0] != 'Z':
                    pids.append(int(d))
            except (OSError, ValueError, IndexError):
                pass
    return pids


def cmdline(pid):
    try:
        return open('/proc/%d/cmdline' % pid).read().replace('\0', ' ')
    except OSError:
        return ''


def node_pid(pg):
    for p in group_pids(pg):
        if 'mesh_nodes/explorer_relay ' in cmdline(p):
            return p
    return None


def slam_running():
    return subprocess.run(['pgrep', '-f', SLAM], stdout=subprocess.DEVNULL).returncode == 0


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return '(%s)\n' % e


def cpu_ticks(pid):
    return sum(int(x) for x in open('/proc/%d/stat' % pid).read().rsplit(')', 1)[1].split()[11:13])


def snapshot(pg, pid, quiet_s, map_info):
    """Quick /proc picture of the frozen node (~0.5 s)."""
    out = ['FREEZE %s  no heartbeat for %.1f s  pgid %d  node pid %s' % (time.strftime('%F %T'), quiet_s, pg, pid),
           'last map seen: %s' % map_info, '']
    if pid:
        try:
            t0 = cpu_ticks(pid)
            time.sleep(0.5)
            out.append('node CPU over 0.5 s: %.0f %%' % ((cpu_ticks(pid) - t0) / os.sysconf('SC_CLK_TCK') / 0.5 * 100))
            out.append('threads (name state wchan):')
            for t in sorted(os.listdir('/proc/%d/task' % pid), key=int):
                name = open('/proc/%d/task/%s/comm' % (pid, t)).read().strip()
                st = open('/proc/%d/task/%s/stat' % (pid, t)).read().rsplit(')', 1)[1].split()[0]
                wc = open('/proc/%d/task/%s/wchan' % (pid, t)).read().strip()
                out.append('  %s %-16s %s %s' % (t, name, st, wc))
            inodes = set()
            for fd in os.listdir('/proc/%d/fd' % pid):
                link = os.readlink('/proc/%d/fd/%s' % (pid, fd))
                if link.startswith('socket:['):
                    inodes.add(link[8:-1])
            out.append('UDP sockets (local, tx_queue:rx_queue hex, drops):')
            for line in open('/proc/net/udp').read().splitlines()[1:]:
                f = line.split()
                if f[9] in inodes:
                    out.append('  port %d  queues %s  drops %s' % (int(f[1].split(':')[1], 16), f[4], f[12]))
        except OSError as e:
            out.append('(node vanished while reading: %s)' % e)
    return out


class Watchdog(Node):
    def __init__(self):
        super().__init__('sender_watchdog')
        q = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(SenderStatus, '/mesh/tf_status', self.seen, q)
        self.create_subscription(SenderStatus, '/mesh/map_status', self.seen, q)
        self.map_info = '-'
        self.create_subscription(MapMetaData, '/map_metadata', self.map_meta,
                                 QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE))
        self.last = self.started = time.monotonic()
        self.seen_once = False                # this sender's first heartbeat seen
        self.grace = GRACE_S
        self.stale = STALE_S                  # current freeze limit (doubles after a quick re-freeze)
        self.replaced_at = None               # time of the last FROZEN replace
        self.dead_since = None
        self.child = None                     # the sender this watchdog started (reaped with poll())
        self.slam_gone = 0
        self.restarts = 0
        self.done = False
        self.create_timer(CHECK_S, self.check)
        log('watching explorer_relay: replace it if no own heartbeat for %.0f s or if it died' % STALE_S)

    def seen(self, _msg):
        now = time.monotonic()
        if self.seen_once and now - self.last >= GAP_LOG_S:
            log('  heartbeat gap %.1f s (limit %.0f s, no replace)' % (now - self.last, self.stale))
        if self.stale > STALE_S and self.replaced_at is not None and now - self.replaced_at >= REFREEZE_S:
            self.stale = STALE_S
            log('  sender healthy for %.0f s: freeze limit back to %.0f s' % (REFREEZE_S, STALE_S))
        self.last = now
        if not self.seen_once:
            self.seen_once = True
            self.grace = GRACE_S
            log('  first heartbeat of this sender after %.1f s' % (self.last - self.started))

    def map_meta(self, m):
        self.map_info = '%dx%d cells (~%d KB) at %s' % (m.width, m.height, m.width * m.height / 1000,
                                                       time.strftime('%T'))

    def start_sender(self, why):
        """Start a new sender at once; returns the path the old relay.log was moved to."""
        if read_pgid() is None or not slam_running():
            log('  mapping is stopping - no new sender')
            self.done = True
            return None
        old = os.path.join(LOGS, time.strftime('relay_frozen_%H%M%S.log'))
        try:
            os.replace(RELAY_LOG, old)
        except OSError:
            old = None
        p = subprocess.Popen(SENDER_CMD, stdout=open(RELAY_LOG, 'w'), stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True, env=dict(os.environ, **SENDER_ENV))
        self.child = p
        open(PGID_FILE, 'w').write('%d\n' % p.pid)
        self.restarts += 1
        log('  new sender started (%s), pid %d, restart #%d' % (why, p.pid, self.restarts))
        self.started = self.last = time.monotonic()
        self.seen_once = False
        self.dead_since = None
        return old

    def replace_frozen(self, pg, quiet_s):
        t0 = time.monotonic()
        pid = node_pid(pg)
        report = snapshot(pg, pid, quiet_s, self.map_info)
        if pid:
            try:
                os.kill(pid, signal.SIGABRT)          # Python stacks -> relay.log, then the node ends
            except ProcessLookupError:
                pass
            for _ in range(10):                       # up to 1 s for the stacks to be written
                time.sleep(0.1)
                if pid not in group_pids(pg):
                    break
        for _ in range(20):                           # KILL the rest; a frozen sender ignores INT/TERM
            left = group_pids(pg)
            if not left:
                break
            for p in left:
                try:
                    os.kill(p, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.1)
        if group_pids(pg):
            log('  group %d still has processes after KILL - starting the new sender anyway' % pg)
        old_log = self.start_sender('it was frozen')
        log('  replaced in %.1f s' % (time.monotonic() - t0))
        path = os.path.join(LOGS, time.strftime('sender_freeze_%Y%m%d_%H%M%S.txt'))
        report += ['', 'wlan0 queue:', run(['tc', '-s', 'qdisc', 'show', 'dev', 'wlan0']),
                   'routes (batctl o):', run(['sudo', '-n', 'batctl', 'o'])]
        if old_log:
            try:
                report += ['--- old relay.log (Python stacks after SIGABRT) ---', open(old_log).read()[-12000:]]
            except OSError:
                pass
        open(path, 'w').write('\n'.join(report) + '\n')
        log('  report: %s' % path)

    def check(self):
        if self.child is not None and self.child.poll() is not None:
            self.child = None                 # reaped: no zombie left in the group
        pg = read_pgid()
        if pg is None:
            log('relay.pgid gone (mapping stopped) - exit')
            self.done = True
            return
        self.slam_gone = 0 if slam_running() else self.slam_gone + 1
        if self.slam_gone >= SLAM_GONE_S:
            log('SLAM not running - exit')
            self.done = True
            return
        now = time.monotonic()
        if not group_pids(pg):                       # dead: crashed, or killed
            if self.dead_since is None:
                self.dead_since = now
                log('sender not running (group %d gone)' % pg)
            elif now - self.dead_since >= DEAD_S:
                self.start_sender('it had died')
            return
        self.dead_since = None
        if self.seen_once:
            if now - self.last < self.stale:
                return
            log('FROZEN: no heartbeat for %.1f s (limit %.0f s)' % (now - self.last, self.stale))
            if self.replaced_at is not None and now - self.replaced_at < REFREEZE_S:
                self.stale = min(MAX_STALE_S, 2 * self.stale)
                log('  froze again within %.0f s of the last replace: next limit %.0f s' % (REFREEZE_S, self.stale))
            self.replaced_at = now
        else:
            if now - self.started < self.grace:
                return
            log('NO FIRST HEARTBEAT in %.0f s: replacing; next grace %.0f s' % (self.grace, min(MAX_GRACE_S, 2 * self.grace)))
            self.grace = min(MAX_GRACE_S, 2 * self.grace)
        self.replace_frozen(pg, now - self.last)


def main():
    rclpy.init()
    w = Watchdog()
    try:
        while rclpy.ok() and not w.done:
            rclpy.spin_once(w, timeout_sec=0.2)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass                                    # stopped by mapping_stop.sh / explore_stop.sh (SIGTERM)
    finally:
        log('watchdog stopped')
        w.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
