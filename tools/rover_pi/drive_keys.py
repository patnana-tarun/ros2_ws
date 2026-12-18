#!/usr/bin/env python3
"""Hand driving for mapping (needs a terminal: ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh).
Fixed presets (the rover cannot hold speeds below ~0.2 m/s), published at 10 Hz on /cmd_vel:
    w  forward          a / d  forward + gentle arc left / right
    x  reverse          q / e  turn on the spot left / right (AVOID: left spins stall)
    s or space  STOP    Ctrl+C / Esc  stop and quit
Safety: auto STOP when no key for AUTO_STOP s; if this program or SSH dies the bridge stops the
rover after 0.5 s. Keep a hand on the motor switch.
Args: ./drive_keys.py [speed=0.25] [arc_rad_s=0.5] [spin_rad_s=1.0]"""
import select, sys, termios, time, tty
import rclpy
from geometry_msgs.msg import TwistStamped

V = float(sys.argv[1]) if len(sys.argv) > 1 else 0.25
ARC = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
SPIN = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
AUTO_STOP = 8.0
KEYS = {'w': (V, 0.0, 'FORWARD'), 'x': (-V, 0.0, 'REVERSE'), 'a': (V, ARC, 'ARC LEFT'),
        'd': (V, -ARC, 'ARC RIGHT'), 'q': (0.0, SPIN, 'SPIN LEFT'), 'e': (0.0, -SPIN, 'SPIN RIGHT'),
        's': (0.0, 0.0, 'STOP'), ' ': (0.0, 0.0, 'STOP')}


def main():
    if not sys.stdin.isatty():
        sys.exit('needs a terminal: ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh')
    rclpy.init(); n = rclpy.create_node('drive_keys')
    pub = n.create_publisher(TwistStamped, 'cmd_vel', 10)
    cmd = [0.0, 0.0]; last_key = time.time()

    def publish():
        m = TwistStamped(); m.header.stamp = n.get_clock().now().to_msg(); m.header.frame_id = 'base_footprint'
        m.twist.linear.x, m.twist.angular.z = cmd
        pub.publish(m)

    n.create_timer(0.1, publish)
    print(__doc__.split('\n', 1)[1].split('Args:')[0])
    settings = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin.fileno())
        while rclpy.ok():
            rclpy.spin_once(n, timeout_sec=0.05)
            if select.select([sys.stdin], [], [], 0)[0]:
                k = sys.stdin.read(1).lower()
                if k in ('\x03', '\x1b'):
                    break
                if k in KEYS:
                    cmd[:] = KEYS[k][:2]; last_key = time.time()
                    print('\r%-11s v %+.2f m/s  w %+.2f rad/s      ' % (KEYS[k][2], cmd[0], cmd[1]), end='', flush=True)
            if cmd != [0.0, 0.0] and time.time() - last_key > AUTO_STOP:
                cmd[:] = [0.0, 0.0]
                print('\rAUTO STOP (no key for %.0f s)              ' % AUTO_STOP, end='', flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, settings)
        cmd[:] = [0.0, 0.0]
        for _ in range(5):
            publish(); time.sleep(0.05)
        print('\nstopped.')
        n.destroy_node(); rclpy.try_shutdown()


if __name__ == '__main__':
    main()
