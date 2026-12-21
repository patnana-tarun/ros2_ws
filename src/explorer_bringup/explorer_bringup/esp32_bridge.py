"""
Bridge to the ESP32 low-level controller (firmware/explorer_esp32) over USB serial.
The ESP32 runs the motors, the 4 wheel encoders and the ICM-20948 IMU; this node gives the
rest of the stack the same topics as the Gazebo simulation.

    ros2 run explorer_bringup esp32_bridge --ros-args -p port:=/dev/ttyUSB0
    ros2 run explorer_bringup esp32_bridge --ros-args -p mock:=true     # no hardware
`port` is a device or any pyserial URL (e.g. socket://host:port).

In:  /cmd_vel (geometry_msgs/TwistStamped) -> 'S,<left>,<right>' side speeds at cmd_rate
     Command shaping (2026-12-18): when the faster side is below min_side_speed, both sides are
     scaled up together (same curvature) so it is min_side_speed. The rover cannot hold slow side
     speeds under turning load: Nav2's slow starts ended in ESP32 "side stalled" FAULTs.
     0 = off. Below stop_speed (both sides) = stop.
     Tight turns (turning radius |v/w| < spin_radius and |w| >= spin_min_rate) become a symmetric spin
     with at least spin_min_side per side: Nav2's slow turns (v ~-0.01..-0.02, w ~0.06) were pivots on
     one side, which the skid-steer cannot do (right side stalled, 37 FAULTs in run 7). 0 = off.
Out: /wheel/odom (nav_msgs/Odometry; vx is what the EKF uses), /joint_states (wheel angles),
     /imu (sensor_msgs/Imu, frame imu_link, gyro bias removed, no orientation)
     /esp32/drive (std_msgs/Float32MultiArray, diagnostics, per T line): [target L, target R (m/s,
     after shaping), applied PWM L, applied PWM R (signed)]
     /esp32/ready (std_msgs/Bool, latched): false while the ESP32 is resetting or calibrating its
     gyro. x2_lidar (pause_topic) stops the X2 meanwhile: its motor shakes the chassis and the
     calibration is REJECTED (gyro sd 0.74 vs 0.10 deg/s at rest, measured 2026-12-11).

ESP32 reset / gyro calibration handling (the ESP32 resets when the port opens and when USB drops):
  not ready <- no T line for 0.4 s (reset or hang), or '# gyro calibration: keep the rover STILL'
  ready     <- T lines flowing again, no calibration running, no retry pending
  '# gyro calibration REJECTED/FAILED' -> send 'G' (re-calibrate) 1 s later, up to 3 times
  While not ready: S commands are 0 (ignore /cmd_vel), and while no telemetry arrives the bridge
  publishes a standing-still /wheel/odom + /imu (the EN pull-downs stop the motors during a
  reset), so the EKF does not coast on its last velocity under SLAM.

Fusion happens in the robot_localization EKF (explorer_description/config/ekf.yaml):
wheel vx + vy = 0, and the gyro's yaw rate. When the front and rear wheels of a side
disagree (a wheel slipping or in the air), vx is sent with a larger covariance so the EKF
leans on its own prediction instead. An encoder that counts nothing for dead_window s while the
other one of its side moves (RF/LF in reverse, 2026-12-18) is left out of that side's speed
instead of halving it.

Skid-steer kinematics use an *effective* track width (track_width), not the geometric
0.176 m: the wheels slide sideways when the robot turns. Calibrate it on the robot: command
a turn rate, measure the actual rate (/imu), and scale track_width by commanded/actual.
"""

import math
from collections import deque
import random
import time

import os
import rclpy
from geometry_msgs.msg import TwistStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import Imu, JointState
from std_msgs.msg import Bool, Float32MultiArray

WHEELS = ['left_front', 'left_middle', 'left_rear', 'right_front', 'right_middle', 'right_rear']
# Telemetry order of the 4 encoders, and which of them each wheel's angle comes from
ENCODED = ['left_front', 'left_rear', 'right_front', 'right_rear']
SOURCE = {'left_front': [0], 'left_middle': [0, 1], 'left_rear': [1],
          'right_front': [2], 'right_middle': [2, 3], 'right_rear': [3]}
IMU_OK, DRIVE_OK, WATCHDOG = 1, 2, 4
READY_GAP = 0.4                                 # s without T lines -> ESP32 reset or hung
CAL_RETRIES = 3                                 # 'G' re-calibrations after a REJECTED one
CAL_TIMEOUT = 6.0                               # s: give up waiting for a calibration result


def checksum(text):
    c = 0
    for ch in text.encode():
        c ^= ch
    return c


def with_checksum(text):
    return f'{text}*{checksum(text):02X}\n'


class Esp32Bridge(Node):
    def __init__(self):
        super().__init__('esp32_bridge')
        for name, default in [('mock', False), ('port', '/dev/ttyUSB0'), ('baud', 115200),
                              ('wheel_radius', 0.0325), ('track_width', 0.43),
                              ('cmd_timeout', 0.5), ('cmd_rate', 20.0),
                              ('slip_ratio', 0.3), ('imu_frame', 'imu_link'),
                              ('gyro_variance', 4e-6), ('accel_variance', 3e-4),
                              ('min_side_speed', 0.0), ('stop_speed', 0.02),
                              ('spin_min_side', 0.0), ('spin_min_rate', 0.02), ('spin_radius', 0.0),
                              ('dead_window', 0.5)]:
            self.declare_parameter(name, default)
        g = lambda name: self.get_parameter(name).value
        self.mock, self.port, self.baud = g('mock'), g('port'), g('baud')
        self.r, self.track = g('wheel_radius'), g('track_width')
        self.cmd_timeout, self.slip_ratio = g('cmd_timeout'), g('slip_ratio')
        self.imu_frame = g('imu_frame')
        self.min_side, self.stop_speed = g('min_side_speed'), g('stop_speed')
        self.spin_min, self.spin_min_rate = g('spin_min_side'), g('spin_min_rate')
        self.spin_radius = g('spin_radius') or self.track / 2   # 0 -> pivot radius (inner side 0)
        self.dead_window = g('dead_window')
        self.recent = deque()                     # (ms, [4 travel deltas]) over dead_window
        self.gyro_var, self.accel_var = g('gyro_variance'), g('accel_variance')

        self.ser = None
        self.buf = b''
        self.target = (0.0, 0.0)                  # left, right side speed (m/s)
        self.last_cmd = None
        self.prev = None                          # previous T line: (ms, [4 travels in m])
        self.x = self.y = self.th = 0.0
        self.flags = 0
        self.lines = 0                            # valid T lines since the last health check
        self.sim = {'ms': 0, 'travel': [0.0] * 4}  # mock ESP32 state
        self.ready = None                         # ESP32 running with a calibrated gyro
        self.calibrating, self.cal_t = False, 0.0
        self.retry_at, self.retries = None, 0
        self.gyro_ok = True
        self.last_t = None                        # monotonic time of the last T line

        self.create_subscription(TwistStamped, 'cmd_vel', self.cmd_cb, 10)
        self.odom_pub = self.create_publisher(Odometry, 'wheel/odom', 10)
        self.js_pub = self.create_publisher(JointState, 'joint_states', 10)
        self.imu_pub = self.create_publisher(Imu, 'imu', 20)
        self.drive_pub = self.create_publisher(Float32MultiArray, 'esp32/drive', 10)
        self.pwm = (0, 0)
        self.ready_pub = self.create_publisher(
            Bool, 'esp32/ready', QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.set_ready(self.mock, 'mock ESP32' if self.mock else 'waiting for the ESP32 gyro calibration')
        if not self.mock:
            self.create_timer(0.05, self.watch)
        self.create_timer(1.0 / g('cmd_rate'), self.send_cmd)
        # 50 Hz: the ESP32 sends ~50 T lines/s; 100 Hz polling cost CPU for nothing on the Pi
        self.create_timer(0.02, self.mock_step if self.mock else self.read_serial)
        self.create_timer(5.0, self.health)
        self.get_logger().info(
            f"esp32_bridge started ({'MOCK - no hardware' if self.mock else self.port}), "
            f'effective track {self.track} m')

    # ---------------- commands -> ESP32
    def cmd_cb(self, msg):
        v, w = msg.twist.linear.x, msg.twist.angular.z
        self.target = self.shape(v, w)
        self.last_cmd = self.get_clock().now()

    def shape(self, v, w):
        half = w * self.track / 2
        if self.spin_min > 0.0 and abs(w) >= self.spin_min_rate and abs(v) < abs(w) * self.spin_radius:
            s = math.copysign(max(abs(half), self.spin_min), w)
            return -s, s
        left, right = v - half, v + half
        fast = max(abs(left), abs(right))
        if fast < self.stop_speed:
            return 0.0, 0.0
        if 0.0 < self.min_side and fast < self.min_side:
            k = self.min_side / fast
            return left * k, right * k
        return left, right

    def send_cmd(self):
        now = self.get_clock().now()
        if self.last_cmd is None or (now - self.last_cmd).nanoseconds / 1e9 > self.cmd_timeout:
            self.target = (0.0, 0.0)
        if self.mock:
            return
        if self.ser is None and not self.open():
            return
        left, right = self.target if self.ready else (0.0, 0.0)   # stand still until ready
        try:
            self.ser.write(with_checksum(f'S,{left:.3f},{right:.3f}').encode())
        except OSError as e:
            self.lost(e)

    # ---------------- serial
    def open(self):
        import serial
        try:
            # DTR/RTS low: the DevKit's auto-reset circuit leaves the ESP32 running
            ser = serial.serial_for_url(self.port, self.baud, timeout=0, do_not_open=True)
            ser.dtr = ser.rts = False
            ser.open()
        except (serial.SerialException, OSError) as e:
            self.get_logger().warn(f'cannot open {self.port}: {e}', throttle_duration_sec=10.0)
            return False
        self.ser, self.buf, self.prev = ser, b'', None
        self.get_logger().info(f'connected to the ESP32 on {self.port}')
        return True

    def lost(self, err):
        self.get_logger().error(f'ESP32 serial lost ({err}); reconnecting')
        try:
            self.ser.close()
        except OSError:
            pass
        self.ser = None

    def read_serial(self):
        if self.ser is None:
            return
        try:
            self.buf += self.ser.read(4096)
        except OSError as e:
            self.lost(e)
            return
        *lines, self.buf = self.buf.split(b'\n')
        self.buf = self.buf[-512:]                # garbage without newlines (wrong port)
        for raw in lines:
            self.on_line(raw.decode('ascii', errors='replace').strip())

    # ---------------- ESP32 reset / gyro calibration -> /esp32/ready
    def set_ready(self, ready, why):
        if ready == self.ready:
            return
        first, self.ready = self.ready is None, ready
        self.ready_pub.publish(Bool(data=ready))
        msg = f'esp32/ready = {str(ready).lower()}: {why}'
        if ready or first:                        # rclpy: one call site = one severity
            self.get_logger().info(msg)
        else:
            self.get_logger().warn(msg)

    def watch(self):
        now = time.monotonic()
        if self.calibrating and now - self.cal_t > CAL_TIMEOUT:
            self.calibrating = False
            self.get_logger().warn(f'no gyro calibration result in {CAL_TIMEOUT:.0f} s')
        if self.retry_at is not None and now >= self.retry_at and self.ser is not None:
            self.retry_at = None
            self.calibrating, self.cal_t = True, now
            self.get_logger().warn(f'asking the ESP32 to re-calibrate the gyro (try {self.retries}/{CAL_RETRIES})')
            try:
                self.ser.write(with_checksum('G').encode())
            except OSError as e:
                self.lost(e)
        if self.last_t is not None and now - self.last_t > READY_GAP:
            self.set_ready(False, f'no ESP32 telemetry for {READY_GAP} s (reset or hang)')
            stamp = self.get_clock().now().to_msg()          # motors are off: hold the robot still
            self.publish_odom(stamp, 0.0, 0.0, False)
            self.publish_imu(stamp, [0.0, 0.0, 0.0], [0.0, 0.0, 9.81])

    def on_cal_text(self, text):
        now = time.monotonic()
        if 'keep the rover STILL' in text:
            self.calibrating, self.cal_t = True, now
            self.set_ready(False, 'ESP32 gyro calibration running')
        elif text.startswith('gyro bias'):
            self.calibrating, self.retries, self.gyro_ok = False, 0, True
        elif 'calibration REJECTED' in text or 'calibration FAILED' in text:
            self.calibrating = False
            if self.retries < CAL_RETRIES:
                self.retries += 1
                self.retry_at = now + 1.0                     # the X2 has stopped by then
            else:
                self.retries, self.gyro_ok = 0, False
                self.get_logger().error(f'gyro NOT calibrated after {CAL_RETRIES} retries: heading '
                                        'will drift. Keep the rover still and restart the bridge')
        elif 'stop the robot before G' in text:
            self.calibrating, self.retry_at = False, now + 0.5

    def on_line(self, line):
        if line.startswith('#'):
            self.get_logger().info(f'ESP32: {line[1:].strip()}')
            self.on_cal_text(line[1:].strip())
            return
        body, star, cs = line.partition('*')
        if not star or not body.startswith('T,'):
            return
        try:
            if int(cs, 16) != checksum(body):
                return
            f = body.split(',')
            ms = int(f[1])
            travel = [int(v) * 1e-6 for v in f[2:6]]
            gyro = [float(v) for v in f[6:9]]
            acc = [float(v) for v in f[9:12]]
            self.flags = int(f[14])
            self.pwm = (int(f[12]), int(f[13]))
        except (ValueError, IndexError):
            return
        self.lines += 1
        self.telemetry(ms, travel, gyro, acc)
        tl, tr = self.target if self.ready else (0.0, 0.0)
        self.drive_pub.publish(Float32MultiArray(data=[float(tl), float(tr), float(self.pwm[0]),
                                                       float(self.pwm[1])]))

    # ---------------- ESP32 telemetry -> ROS
    def telemetry(self, ms, travel, gyro, acc):
        self.last_t = time.monotonic()
        if not self.ready and not self.calibrating and self.retry_at is None:
            self.set_ready(True, 'ESP32 running, gyro ' + ('calibrated' if self.gyro_ok else 'NOT calibrated'))
        stamp = self.get_clock().now().to_msg()
        if self.flags & IMU_OK:
            self.publish_imu(stamp, gyro, acc)
        if self.prev is None or ms <= self.prev[0]:   # first line, or the ESP32 restarted
            self.prev = (ms, travel)
            return
        dt = (ms - self.prev[0]) / 1000.0
        d = [a - b for a, b in zip(travel, self.prev[1])]
        self.prev = (ms, travel)

        self.recent.append((ms, d))
        while ms - self.recent[0][0] > self.dead_window * 1000:
            self.recent.popleft()
        tot = [sum(abs(x[1][i]) for x in self.recent) for i in range(4)]
        side, dead = [], False
        for a, b in ((0, 1), (2, 3)):            # front, rear of each side
            if tot[a] < 0.003 and tot[b] > 0.02:  # < 1 count (5.2 mm) vs > 4 counts
                side.append(d[b]); dead = True
            elif tot[b] < 0.003 and tot[a] > 0.02:
                side.append(d[a]); dead = True
            else:
                side.append((d[a] + d[b]) / 2)
        dl, dr = side
        ds, dth = (dl + dr) / 2, (dr - dl) / self.track
        self.x += ds * math.cos(self.th + dth / 2)
        self.y += ds * math.sin(self.th + dth / 2)
        self.th += dth
        slip = not dead and any(abs(a - b) > self.slip_ratio * max(abs(a), abs(b), 0.005 * dt)
                                for a, b in ((d[0], d[1]), (d[2], d[3])))
        self.publish_odom(stamp, ds / dt, dth / dt, slip, dead)

        js = JointState()
        js.header.stamp = stamp
        js.name = [f'{w}_wheel_joint' for w in WHEELS] + ['left_bogie_joint', 'right_bogie_joint']
        js.position = [sum(travel[i] for i in SOURCE[w]) / len(SOURCE[w]) / self.r
                       for w in WHEELS] + [0.0, 0.0]   # bogie angle not sensed
        self.js_pub.publish(js)

    def publish_odom(self, stamp, vx, wz, slip, dead=False):
        o = Odometry()
        o.header.stamp = stamp
        o.header.frame_id = 'odom'
        o.child_frame_id = 'base_footprint'
        o.pose.pose.position.x, o.pose.pose.position.y = self.x, self.y
        o.pose.pose.orientation.z, o.pose.pose.orientation.w = math.sin(self.th / 2), math.cos(self.th / 2)
        o.twist.twist.linear.x, o.twist.twist.angular.z = vx, wz
        pc = [0.0] * 36
        pc[0] = pc[7] = 0.05
        pc[14] = pc[21] = pc[28] = 1e3
        pc[35] = 0.5
        o.pose.covariance = pc
        # vy = 0 is the skid-steer constraint; wheel yaw rate is poor (the EKF takes the gyro's)
        tc = [0.0] * 36
        tc[0] = 0.25 if slip else 0.01 if dead else 0.002
        tc[7], tc[14], tc[21], tc[28], tc[35] = 0.001, 1e3, 1e3, 1e3, 0.5
        o.twist.covariance = tc
        self.odom_pub.publish(o)

    def publish_imu(self, stamp, gyro, acc):
        m = Imu()
        m.header.stamp = stamp
        m.header.frame_id = self.imu_frame
        m.orientation_covariance[0] = -1.0       # no orientation estimate
        m.angular_velocity.x, m.angular_velocity.y, m.angular_velocity.z = gyro
        m.linear_acceleration.x, m.linear_acceleration.y, m.linear_acceleration.z = acc
        for i in (0, 4, 8):
            m.angular_velocity_covariance[i] = self.gyro_var
            m.linear_acceleration_covariance[i] = self.accel_var
        self.imu_pub.publish(m)

    def health(self):
        if self.mock or self.ser is None:
            return
        if self.lines == 0:
            self.get_logger().warn(f'no telemetry from the ESP32 on {self.port} for 5 s: wrong port '
                                   '(the LiDAR?), firmware not flashed, or still booting')
        elif not self.flags & IMU_OK:
            self.get_logger().warn('ESP32 reports no IMU data: check the ICM-20948 wiring')
        elif not self.flags & DRIVE_OK:
            self.get_logger().warn('ESP32 drive disabled: set TICKS_PER_REV in config.h',
                                   throttle_duration_sec=60.0)
        self.lines = 0

    # ---------------- mock ESP32: follows the targets exactly, IMU chip facing down (URDF)
    def mock_step(self):
        s = self.sim
        s['ms'] += 10
        for i in range(4):
            s['travel'][i] += self.target[0 if i < 2 else 1] * 0.01
        wz = (self.target[1] - self.target[0]) / self.track
        um = [round(t * 1e6) for t in s['travel']]
        noise = lambda: random.gauss(0.0, 0.001)
        # imu_link is rolled 180 deg: robot yaw rate shows as -z, gravity as -9.81 on z
        body = (f"T,{s['ms']},{um[0]},{um[1]},{um[2]},{um[3]},{noise():.5f},{noise():.5f},"
                f'{-wz + noise():.5f},0.000,0.000,-9.807,0,0,{IMU_OK | DRIVE_OK}')
        self.on_line(with_checksum(body).strip())


def spin(node):
    """Spin with rclpy's EventsExecutor (C++ event queue, one thread, same callbacks). The default
    SingleThreadedExecutor rebuilds its wait set in Python on every wake-up: 70-84 % of this node's CPU
    on the Pi (py-spy, 2026-12-21). ROVER_EXECUTOR=single restores the default executor."""
    if os.environ.get('ROVER_EXECUTOR', 'events') == 'single':
        rclpy.spin(node)
        return
    from rclpy.experimental import EventsExecutor
    ex = EventsExecutor()
    ex.add_node(node)
    try:
        ex.spin()
    finally:
        ex.shutdown()


def main(args=None):
    rclpy.init(args=args)
    node = Esp32Bridge()
    try:
        spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node.ser is not None:
            try:
                node.ser.write(with_checksum('S,0,0').encode())
            except OSError:
                pass                              # the ESP32's watchdog stops it anyway
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
