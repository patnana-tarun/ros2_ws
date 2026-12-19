#!/usr/bin/env python3
"""TAKE OVER from Nav2 during an exploration run (explore_start.sh), from the laptop:
    ssh -t fyp@<pi> ~/rover_tests/takeover.sh            (mesh: fyp@192.168.123.2)
While this runs, explore_coordinator gets a heartbeat on /manual_override: it CANCELS the current Nav2
goal and sends no new ones; frontier/TAD, SLAM and the rest keep running. You drive, e.g. to the TAD
goal shown below, around an area the rover must not enter. Quit (Esc / Ctrl+C / closed terminal) = the
rover stops and the coordinator RESUMES with the next TAD goal within ~1 s (Nav2 drives again).
Keys (fixed presets, like drive_keys.py; the rover cannot hold speeds below ~0.2 m/s):
    w  forward          a / d  forward + arc left / right
    x  reverse          q / e  turn on the spot left / right
    s or space  STOP    Esc / Ctrl+C  stop and HAND BACK to Nav2
Auto STOP after 8 s without a key (still in manual: Nav2 resumes only when you quit).
Commands go to /cmd_vel_nav (velocity smoother + collision monitor still stop the rover at obstacles);
--direct sends to /cmd_vel instead (no collision monitor: for when it blocks, e.g. stale LiDAR).
FALLBACK: if nothing at all comes out on /cmd_vel for 1 s while you drive (Nav2's velocity smoother /
collision monitor frozen, as in the 2026-12-19 mesh run), it switches to /cmd_vel by itself and says so.
(A collision-monitor STOP still publishes zeros on /cmd_vel, so it does not trigger the fallback.)
Args: ./takeover.py [--direct] [speed=0.25] [arc_rad_s=0.5] [spin_rad_s=1.0]"""
import math, select, sys, termios, time, tty
import rclpy
from geometry_msgs.msg import PoseStamped, TwistStamped
from std_msgs.msg import Bool
from tf2_ros import Buffer, TransformListener

argv = [a for a in sys.argv[1:] if a != '--direct']
DIRECT = '--direct' in sys.argv
V = float(argv[0]) if len(argv) > 0 else 0.25
ARC = float(argv[1]) if len(argv) > 1 else 0.5
SPIN = float(argv[2]) if len(argv) > 2 else 1.0
AUTO_STOP = 8.0
KEYS = {'w': (V, 0.0, 'FORWARD'), 'x': (-V, 0.0, 'REVERSE'), 'a': (V, ARC, 'ARC LEFT'),
        'd': (V, -ARC, 'ARC RIGHT'), 'q': (0.0, SPIN, 'SPIN LEFT'), 'e': (0.0, -SPIN, 'SPIN RIGHT'),
        's': (0.0, 0.0, 'STOP'), ' ': (0.0, 0.0, 'STOP')}


def main():
    if not sys.stdin.isatty():
        sys.exit('needs a terminal: ssh -t fyp@<pi> ~/rover_tests/takeover.sh')
    rclpy.init(); n = rclpy.create_node('takeover_keys')
    pubs = {t: n.create_publisher(TwistStamped, t, 10) for t in ('/cmd_vel_nav', '/cmd_vel')}
    ovr = n.create_publisher(Bool, '/manual_override', 10)
    tfb = Buffer(); TransformListener(tfb, n)
    st = {'cmd': (0.0, 0.0), 'name': 'STOP', 'key_t': time.time(), 'goal': None,
          'topic': '/cmd_vel' if DIRECT else '/cmd_vel_nav', 'nz_t': None, 'out_t': 0.0}
    n.create_subscription(TwistStamped, '/cmd_vel', lambda m: st.__setitem__('out_t', time.time()), 10)
    n.create_subscription(PoseStamped, '/best_goal', lambda m: st.__setitem__('goal', m), 10)

    def publish():
        m = TwistStamped(); m.header.stamp = n.get_clock().now().to_msg(); m.header.frame_id = 'base_footprint'
        m.twist.linear.x, m.twist.angular.z = st['cmd']
        pubs[st['topic']].publish(m)

    def check_chain():
        """Driving via /cmd_vel_nav but /cmd_vel silent for 1 s -> Nav2 is not passing commands: go direct."""
        now = time.time()
        moving = st['cmd'] != (0.0, 0.0)
        st['nz_t'] = (st['nz_t'] or now) if moving else None
        if (st['topic'] == '/cmd_vel_nav' and moving and now - st['nz_t'] > 1.0 and now - st['out_t'] > 1.0):
            st['topic'] = '/cmd_vel'
            print('\n!! Nav2 passes no commands (nothing on /cmd_vel for 1 s): DIRECT to /cmd_vel now '
                  '- NO collision monitor, drive carefully', flush=True)

    n.create_timer(0.1, publish)
    n.create_timer(0.2, check_chain)
    n.create_timer(0.2, lambda: ovr.publish(Bool(data=True)))

    def status():
        g, where = st['goal'], 'TAD goal: none yet'
        try:
            t = tfb.lookup_transform('map', 'base_footprint', rclpy.time.Time())
            x, y = t.transform.translation.x, t.transform.translation.y
            q = t.transform.rotation
            yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
            if g is not None:
                gx, gy = g.pose.position.x, g.pose.position.y
                b = math.degrees((math.atan2(gy - y, gx - x) - yaw + math.pi) % (2 * math.pi) - math.pi)
                where = 'TAD goal (%.2f, %.2f): %.2f m, %3.0f deg %s' % (
                    gx, gy, math.hypot(gx - x, gy - y), abs(b), 'LEFT ' if b > 0 else 'RIGHT')
            where += ' | rover (%.2f, %.2f)' % (x, y)
        except Exception:
            where += ' | rover pose: no map->base_footprint yet'
        print('\r%-10s %s%s   ' % (st['name'], where, ' [DIRECT]' if st['topic'] == '/cmd_vel' else ''),
              end='', flush=True)

    n.create_timer(0.5, status)
    print('Keys' + __doc__.split('Keys', 1)[1].split('Commands go to')[0])
    print('MANUAL: Nav2 goal cancelled, exploration paused. Commands -> %s\n' % st['topic'])
    settings = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin.fileno())
        while rclpy.ok():
            rclpy.spin_once(n, timeout_sec=0.05)
            if select.select([sys.stdin], [], [], 0)[0]:
                k = sys.stdin.read(1)
                if k in ('\x1b', '\x03'):
                    break
                if k in KEYS:
                    v, w, st['name'] = KEYS[k]; st['cmd'] = (v, w); st['key_t'] = time.time()
            if st['cmd'] != (0.0, 0.0) and time.time() - st['key_t'] > AUTO_STOP:
                st['cmd'], st['name'] = (0.0, 0.0), 'AUTO STOP'
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, settings)
        st['cmd'] = (0.0, 0.0)
        for _ in range(3):
            pubs['/cmd_vel'].publish(TwistStamped())     # stop on both, whichever path is alive
            publish(); time.sleep(0.05)
        ovr.publish(Bool(data=False))            # coordinator resumes now (else after 1 s without heartbeat)
        time.sleep(0.2)
        print('\nstopped - HANDED BACK: Nav2 drives to the next TAD goal.')
        n.destroy_node(); rclpy.try_shutdown()


if __name__ == '__main__':
    main()
